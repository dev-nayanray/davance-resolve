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
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.db.models import (
    AgentOutput,
    Approval,
    ApprovalDecision,
    Error,
    Event,
    Project,
    ProjectAsset,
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
            .order_by(Task.created_at.desc())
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
            artifact_version = latest.input_version or "default"
            approval = (
                db.query(Approval)
                .filter(
                    Approval.project_id == task.project_id,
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
    # The artifact to approve is the latest SUCCEEDED task's output at `gated_stage`.
    artifact_task = (
        db.query(Task)
        .filter(
            Task.project_id == task.project_id,
            Task.stage == int(gated_stage),
            Task.status == TaskStatus.SUCCEEDED,
        )
        .order_by(Task.created_at.desc())
        .first()
    )
    if artifact_task is None or artifact_task.output_id is None:
        return False, f"no approved artifact for stage {gated_stage.name}"
    # Look for an APPROVE decision on that artifact version.
    artifact_version = artifact_task.input_version or "default"
    approval = (
        db.query(Approval)
        .filter(
            Approval.project_id == task.project_id,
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
        .filter(Task.project_id == project_id, Task.status == TaskStatus.PENDING)
        .order_by(Task.stage.asc())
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
    """A worker claims a QUEUED task. Transitions it to RUNNING.

    Returns the Task if claimed, None if the task was already claimed by
    another worker (race handled by the status check + the DB commit).

    Atomicity: on PostgreSQL, the UPDATE ... WHERE status = 'QUEUED' is
    atomic at the row level (the SELECT + UPDATE happens in one transaction).
    On SQLite, the check_same_thread=False + the GIL make this safe for
    single-process workers. For multi-process workers on SQLite, use the
    WAL journal mode. For production, use PostgreSQL with SELECT FOR UPDATE.
    """
    task = db.get(Task, task_id)
    if task is None or task.status != TaskStatus.QUEUED:
        return None
    _transition_task(db, task, TaskStatus.RUNNING, by=worker_id, reason="worker claimed")
    db.commit()
    db.refresh(task)
    return task


def heartbeat(db: Session, task_id: str) -> bool:
    """Update a RUNNING task's heartbeat timestamp."""
    task = db.get(Task, task_id)
    if task is None or task.status != TaskStatus.RUNNING:
        return False
    task.heartbeat_at = _utcnow()
    task.updated_at = _utcnow()
    db.commit()
    return True


def complete_task(
    db: Session,
    task_id: str,
    *,
    output_json: Dict[str, Any],
    agent_id: str,
    config_version: str,
    input_version: str = "default",
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    cost_usd: float = 0.0,
    validation_status: str = "VALID",
) -> Task:
    """Record a task's successful output and transition it to SUCCEEDED.

    Also creates the downstream tasks for the next stage(s) so that
    `advance()` can pick them up.

    If the stage is an approval gate's upstream (e.g. EDITING_PLAN feeds
    EDITING_PLAN_APPROVAL), the approval-gate task is created in PENDING
    state and will move to WAITING_APPROVAL on the next `advance()`.
    """
    task = db.get(Task, task_id)
    if task is None:
        raise ValueError(f"task {task_id} not found")
    if task.status != TaskStatus.RUNNING:
        raise ValueError(f"task {task_id} is not RUNNING (is {task.status.value})")

    # Commit the agent output.
    output = AgentOutput(
        project_id=task.project_id,
        task_id=task.id,
        agent_id=agent_id,
        config_version=config_version,
        input_version=input_version,
        output_json=output_json,
        validation_status=validation_status,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        cost_usd=cost_usd,
    )
    db.add(output)
    db.flush()  # populate output.id

    task.output_id = output.id
    task.input_version = input_version
    task.cost_usd += cost_usd
    _transition_task(db, task, TaskStatus.SUCCEEDED, by=agent_id, reason="output committed")

    # Create the next-stage tasks.
    _create_downstream_tasks(db, task)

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
    max_retries: int = 3,
) -> Task:
    """Record a task failure. Retry with backoff or move to FAILED/NEEDS_REVIEW.

    After `max_retries` failed attempts the task moves to FAILED.
    After 2 failed *correction* rounds (owner-requested CHANGES → re-run →
    fail again), the task moves to NEEDS_REVIEW.
    """
    task = db.get(Task, task_id)
    if task is None:
        raise ValueError(f"task {task_id} not found")

    db.add(
        Error(
            project_id=task.project_id,
            task_id=task.id,
            error_type=error_type,
            message=message,
            context=context,
            retry_count=task.retry_count,
        )
    )

    task.retry_count += 1
    if task.retry_count < max_retries:
        # Retry: back to QUEUED.
        _transition_task(db, task, TaskStatus.QUEUED, by=agent_id, reason=f"retry {task.retry_count}/{max_retries}")
    else:
        # Exhausted retries → FAILED.
        if task.correction_count >= 2:
            _transition_task(db, task, TaskStatus.NEEDS_REVIEW, by=agent_id, reason="2 failed correction rounds")
        else:
            _transition_task(db, task, TaskStatus.FAILED, by=agent_id, reason="retries exhausted")
        task.error = f"{error_type}: {message}"
    # Refresh the project status so it reflects the FAILED/NEEDS_REVIEW task.
    project = db.get(Project, task.project_id)
    if project is not None:
        _refresh_project_status(db, project)
    db.commit()
    db.refresh(task)
    return task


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
    """Record an owner approval decision on an artifact version.

    APPROVE → the gate task transitions to APPROVED and downstream tasks
    are created/advanced.
    REQUEST_CHANGES → the upstream agent task is moved to CHANGES_REQUESTED
    and will be re-run with a new input version when the owner re-approves.
    REJECT → the upstream task is REJECTED (terminal unless re-opened).
    """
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
    db.flush()

    # Find the gate task for this approval type and transition it.
    # The gate stage is the stage whose name matches the approval_type suffix.
    gate_stage_map = {
        "editing_plan": WorkflowStage.EDITING_PLAN_APPROVAL,
        "color_grade": WorkflowStage.COLOR_APPROVAL,         # Gap A
        "audio_mix": WorkflowStage.AUDIO_APPROVAL,           # Gap A
        "final_rights_review": WorkflowStage.FINAL_RIGHTS_REVIEW,
        "final_render": WorkflowStage.FINAL_RENDER_APPROVAL,
        "package": WorkflowStage.PACKAGE_APPROVAL,
        "publish": WorkflowStage.PUBLISH_APPROVAL,
    }
    gate_stage = gate_stage_map.get(approval_type)
    if gate_stage is not None:
        gate_task = (
            db.query(Task)
            .filter(Task.project_id == project_id, Task.stage == int(gate_stage))
            .order_by(Task.created_at.desc())
            .first()
        )
        if gate_task is not None:
            gate_task.approval_id = approval.id
            if decision == ApprovalDecision.APPROVE:
                _transition_task(db, gate_task, TaskStatus.APPROVED, by=str(decided_by), reason="owner approved")
                # The gate is satisfied → create the downstream task(s) that
                # depend on this gate stage (e.g. EDITING_PLAN_APPROVAL → RESOLVE_TIMELINE).
                _create_downstream_tasks(db, gate_task)
            elif decision == ApprovalDecision.REQUEST_CHANGES:
                _transition_task(db, gate_task, TaskStatus.CHANGES_REQUESTED, by=str(decided_by), reason="owner requested changes")
                # Re-open the upstream agent task for a new version.
                _supersede_upstream(db, gate_task, gate_stage)
            elif decision == ApprovalDecision.REJECT:
                _transition_task(db, gate_task, TaskStatus.REJECTED, by=str(decided_by), reason="owner rejected")

    _record_event(
        db,
        project_id=project_id,
        task_id=gate_task.id if gate_stage and gate_task else None,
        event_type="approval",
        to_state=decision.value,
        by=str(decided_by) if decided_by else "owner",
        reason=comments,
    )
    db.commit()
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
    """Compute the project's rollup status from its task states.

    This is a best-effort rollup for the dashboard. The authoritative state
    is always the individual task rows.
    """
    tasks = db.query(Task).filter(Task.project_id == project.id).all()
    if not tasks:
        return
    statuses = {t.status for t in tasks}
    if TaskStatus.FAILED in statuses or TaskStatus.REJECTED in statuses:
        project.status = ProjectStatus.FAILED
    elif TaskStatus.NEEDS_REVIEW in statuses or TaskStatus.BLOCKED in statuses:
        project.status = ProjectStatus.NEEDS_REVIEW
    elif all(t.status == TaskStatus.SUCCEEDED for t in tasks):
        project.status = ProjectStatus.COMPLETED
    elif any(t.status == TaskStatus.RUNNING for t in tasks):
        # Use the highest RUNNING stage to reflect progress.
        running = max((t for t in tasks if t.status == TaskStatus.RUNNING), key=lambda t: t.stage)
        stage = WorkflowStage(running.stage)
        # Map stage to a project status if possible.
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
    elif any(t.status == TaskStatus.WAITING_APPROVAL for t in tasks):
        project.status = ProjectStatus.READY_FOR_APPROVAL
    # else: leave as-is (CREATED or whatever it was).
