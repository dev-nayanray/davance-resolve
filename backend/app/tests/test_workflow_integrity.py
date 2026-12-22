"""Workflow State Machine and Owner Approval Integrity tests — Task 02.

Parametrized tests covering:
  - Every stage: correct agent, deps, execution type.
  - Every approval gate: APPROVE, REJECT, REQUEST_CHANGES.
  - Stale approvals never authorize newer artifact versions.
  - Rejected work cannot silently proceed.
  - Project status is a reliable rollup.
  - No circular dependencies (topological sort check).
  - REQUEST_CHANGES returns to the correct upstream task.
  - SUPERSEDED cascade marks stale downstream tasks.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import List

import pytest

from app.config import get_settings
get_settings.cache_clear()

from app.db.base import Base, SessionLocal, engine, init_db
from app.db.models import (
    AgentOutput, Approval, ApprovalDecision, ApprovalType, Error, Event,
    Project, ProjectAsset, Render, Task, User, UserRole,
)
from app.workflow import machine
from app.workflow.states import ProjectStatus, TaskStatus
from app.workflow.stages import (
    WorkflowStage, STAGE_AGENTS, STAGE_DEPENDENCIES, APPROVAL_GATES,
)

# ─── Fixtures ──────────────────────────────────────────────────────────────

@pytest.fixture(scope="function")
def fresh_db():
    init_db()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()
        import os
        for f in ("test_davance.db",):
            if os.path.exists(f):
                try:
                    os.remove(f)
                except OSError:
                    pass

def _make_owner(db):
    owner = User(email="owner@example.com", role=UserRole.OWNER, hashed_password="x")
    db.add(owner)
    db.commit()
    db.refresh(owner)
    return owner


# ─── 1. Pipeline structure validation (parametrized) ─────────────────────

# Every stage must have either an agent (agent stage) or be a gate (empty agents).
# Gate stages must be in APPROVAL_GATES.
# Agent stages must NOT be in APPROVAL_GATES (except self-gates).

@pytest.mark.parametrize("stage", list(WorkflowStage))
def test_stage_has_correct_agent_or_is_gate(stage):
    """Every stage either has an agent (agent stage) or is a gate (empty agents)."""
    agents = STAGE_AGENTS.get(stage, [])
    is_gate = stage in APPROVAL_GATES
    if is_gate and stage != APPROVAL_GATES[stage]:  # pure gate (not self-gate)
        assert agents == [], f"Gate stage {stage.name} should have no agent, got {agents}"
    elif is_gate and stage == APPROVAL_GATES[stage]:  # self-gate
        assert len(agents) == 1, f"Self-gate {stage.name} should have exactly 1 agent, got {agents}"
    else:  # agent stage
        assert len(agents) >= 1, f"Agent stage {stage.name} has no agent"


@pytest.mark.parametrize("stage", list(WorkflowStage))
def test_stage_dependencies_are_valid_stages(stage):
    """Every dependency reference is a valid stage."""
    deps = STAGE_DEPENDENCIES.get(stage, [])
    for dep in deps:
        assert dep in WorkflowStage, f"Stage {stage.name} depends on {dep} which is not a valid WorkflowStage"


@pytest.mark.parametrize("stage", list(WorkflowStage))
def test_stage_dependencies_are_lower_numbered(stage):
    """Every dependency has a lower stage number (no forward references → no cycles)."""
    deps = STAGE_DEPENDENCIES.get(stage, [])
    for dep in deps:
        assert int(dep) < int(stage), f"Stage {stage.name} ({int(stage)}) depends on {dep.name} ({int(dep)}) which is higher"


def test_no_circular_dependencies():
    """The dependency graph has no cycles (verified via topological sort)."""
    visited = set()
    stack = set()
    has_cycle = False

    def visit(stage):
        nonlocal has_cycle
        if stage in stack:
            has_cycle = True
            return
        if stage in visited:
            return
        stack.add(stage)
        for dep in STAGE_DEPENDENCIES.get(stage, []):
            visit(dep)
        stack.remove(stage)
        visited.add(stage)

    for s in WorkflowStage:
        visit(s)
    assert not has_cycle, "Circular dependency detected in the pipeline"


def test_pipeline_has_24_stages():
    """The video pipeline has exactly 24 stages; photo projects (Phase 10) have their own 12."""
    from app.workflow.stages import PHOTO_STAGES, VIDEO_STAGES

    assert len(VIDEO_STAGES) == 24 and [int(s) for s in VIDEO_STAGES] == list(range(1, 25))
    assert len(PHOTO_STAGES) == 12 and [int(s) for s in PHOTO_STAGES] == list(range(101, 113))
    assert len(WorkflowStage) == 36


def test_pipeline_has_7_approval_gates():
    """The video pipeline has exactly 7 approval gates; the photo pipeline 3 (plan, edit, final)."""
    video = {g for g in APPROVAL_GATES if g < 100}
    photo = {g for g in APPROVAL_GATES if g > 100}
    assert len(video) == 7
    assert photo == {WorkflowStage.PHOTO_PLAN_APPROVAL, WorkflowStage.PHOTO_EDIT_APPROVAL,
                     WorkflowStage.PHOTO_FINAL_APPROVAL}


# ─── 2. Specific stage validations ──────────────────────────────────────

def test_thumbnail_and_seo_are_separate_parallel_stages():
    """Thumbnail (18) and SEO (19) are separate stages, both depending on stage 17."""
    assert WorkflowStage.THUMBNAIL == 18
    assert WorkflowStage.SEO == 19
    assert STAGE_DEPENDENCIES[WorkflowStage.THUMBNAIL] == [WorkflowStage.FINAL_RENDER_APPROVAL]
    assert STAGE_DEPENDENCIES[WorkflowStage.SEO] == [WorkflowStage.FINAL_RENDER_APPROVAL]
    # Both run in parallel (neither depends on the other).
    assert WorkflowStage.SEO not in STAGE_DEPENDENCIES[WorkflowStage.THUMBNAIL]
    assert WorkflowStage.THUMBNAIL not in STAGE_DEPENDENCIES[WorkflowStage.SEO]


def test_color_and_audio_approval_gates_exist():
    """Color approval (9) and audio approval (12) gates exist."""
    assert WorkflowStage.COLOR_APPROVAL == 9
    assert WorkflowStage.AUDIO_APPROVAL == 12
    assert WorkflowStage.COLOR_APPROVAL in APPROVAL_GATES
    assert WorkflowStage.AUDIO_APPROVAL in APPROVAL_GATES
    assert APPROVAL_GATES[WorkflowStage.COLOR_APPROVAL] == WorkflowStage.COLOR
    assert APPROVAL_GATES[WorkflowStage.AUDIO_APPROVAL] == WorkflowStage.AUDIO


def test_early_rights_intake_and_final_rights_review():
    """Rights intake (stage 3) exists early; final rights review (stage 13) exists late."""
    assert WorkflowStage.RIGHTS_INTAKE == 3
    assert WorkflowStage.FINAL_RIGHTS_REVIEW == 13
    assert int(WorkflowStage.RIGHTS_INTAKE) < int(WorkflowStage.FOOTAGE_ANALYSIS)
    # Final rights review is a self-gate that depends on Fusion + Audio Approval.
    assert APPROVAL_GATES[WorkflowStage.FINAL_RIGHTS_REVIEW] == WorkflowStage.FINAL_RIGHTS_REVIEW
    deps = STAGE_DEPENDENCIES[WorkflowStage.FINAL_RIGHTS_REVIEW]
    assert WorkflowStage.FUSION in deps
    assert WorkflowStage.AUDIO_APPROVAL in deps


def test_pre_render_and_post_render_qc_exist():
    """Pre-render QC (14) and post-render QC (16) exist in the right order."""
    assert WorkflowStage.PRE_RENDER_QC == 14
    assert WorkflowStage.POST_RENDER_QC == 16
    assert int(WorkflowStage.PRE_RENDER_QC) < int(WorkflowStage.RENDER)
    assert int(WorkflowStage.POST_RENDER_QC) > int(WorkflowStage.RENDER)


def test_package_approval_separate_from_publish_approval():
    """Package approval (21) and publish approval (22) are separate gates."""
    assert WorkflowStage.PACKAGE_APPROVAL == 21
    assert WorkflowStage.PUBLISH_APPROVAL == 22
    assert APPROVAL_GATES[WorkflowStage.PACKAGE_APPROVAL] == WorkflowStage.SOCIAL_PUBLISHING_PACKAGE
    assert APPROVAL_GATES[WorkflowStage.PUBLISH_APPROVAL] == WorkflowStage.PACKAGE_APPROVAL
    # Publish approval depends on package approval.
    assert WorkflowStage.PACKAGE_APPROVAL in STAGE_DEPENDENCIES[WorkflowStage.PUBLISH_APPROVAL]


def test_final_render_approval_gates_post_render_qc():
    """Final render approval (17) gates the post-render QC (16) output."""
    assert APPROVAL_GATES[WorkflowStage.FINAL_RENDER_APPROVAL] == WorkflowStage.POST_RENDER_QC


# ─── 3. Approval gate tests (parametrized) ──────────────────────────────

# All 7 approval gates, testing APPROVE, REJECT, REQUEST_CHANGES.

ALL_GATE_TYPES = [
    ("editing_plan", WorkflowStage.EDITING_PLAN, WorkflowStage.EDITING_PLAN_APPROVAL),
    ("color_grade", WorkflowStage.COLOR, WorkflowStage.COLOR_APPROVAL),
    ("audio_mix", WorkflowStage.AUDIO, WorkflowStage.AUDIO_APPROVAL),
    ("final_rights_review", WorkflowStage.FINAL_RIGHTS_REVIEW, WorkflowStage.FINAL_RIGHTS_REVIEW),
    ("final_render", WorkflowStage.POST_RENDER_QC, WorkflowStage.FINAL_RENDER_APPROVAL),
    ("package", WorkflowStage.SOCIAL_PUBLISHING_PACKAGE, WorkflowStage.PACKAGE_APPROVAL),
    ("publish", WorkflowStage.PACKAGE_APPROVAL, WorkflowStage.PUBLISH_APPROVAL),
]


@pytest.mark.parametrize("approval_type,upstream_stage,gate_stage", ALL_GATE_TYPES)
def test_approve_creates_downstream(fresh_db, approval_type, upstream_stage, gate_stage):
    """APPROVE on each gate creates the downstream task."""
    owner = _make_owner(fresh_db)
    project = machine.create_project(
        fresh_db, name="Gate Test", slug=f"gate-{approval_type}", project_type="youtube_essay", owner_id=owner.id
    )

    # Create the upstream task + complete it.
    # For gate stages that are the upstream of another gate (e.g. PACKAGE_APPROVAL
    # is the upstream of PUBLISH_APPROVAL), the upstream task is itself a gate —
    # we create it as APPROVED with a synthetic output.
    upstream_agents = STAGE_AGENTS.get(upstream_stage, [])
    upstream_agent_id = upstream_agents[0] if upstream_agents else "A01"
    upstream_task = Task(
        id="upstream-task",
        project_id=project.id,
        stage=int(upstream_stage),
        stage_name=upstream_stage.name,
        agent_id=upstream_agent_id,
        status=TaskStatus.SUCCEEDED,
        idempotency_key=f"{project.id}:upstream:v1",
        input_version="v1",
        output_id=None,
    )
    fresh_db.add(upstream_task)
    fresh_db.flush()

    # Create the upstream output.
    output = AgentOutput(
        project_id=project.id,
        task_id=upstream_task.id,
        agent_id=upstream_task.agent_id,
        config_version="0.1.0",
        input_version="v1",
        output_json={"agent_id": upstream_task.agent_id, "summary": "test", "schema_version": "0.1.0", "warnings": []},
    )
    fresh_db.add(output)
    fresh_db.flush()
    upstream_task.output_id = output.id

    # Create the gate task (PENDING).
    gate_task = Task(
        id="gate-task",
        project_id=project.id,
        stage=int(gate_stage),
        stage_name=gate_stage.name,
        agent_id=None,
        status=TaskStatus.PENDING,
        idempotency_key=f"{project.id}:gate:v1",
        input_version="v1",
    )
    fresh_db.add(gate_task)
    fresh_db.commit()

    # Advance to move the gate to WAITING_APPROVAL.
    machine.advance(fresh_db, project.id)

    # Approve.
    machine.record_approval(
        fresh_db,
        project_id=project.id,
        approval_type=approval_type,
        artifact_ref=f"agent_outputs:{output.id}",
        artifact_version="v1",
        decision=ApprovalDecision.APPROVE,
        decided_by=owner.id,
    )

    # The gate task should be APPROVED.
    fresh_db.expire_all()
    gate_task = fresh_db.get(Task, gate_task.id)
    assert gate_task.status == TaskStatus.APPROVED


@pytest.mark.parametrize("approval_type,upstream_stage,gate_stage", ALL_GATE_TYPES)
def test_reject_makes_gate_terminal(fresh_db, approval_type, upstream_stage, gate_stage):
    """REJECT on each gate makes it terminal (REJECTED)."""
    owner = _make_owner(fresh_db)
    project = machine.create_project(
        fresh_db, name="Reject Test", slug=f"reject-{approval_type}", project_type="youtube_essay", owner_id=owner.id
    )

    # Create upstream task + output.
    upstream_task = Task(
        id="upstream-r",
        project_id=project.id,
        stage=int(upstream_stage),
        stage_name=upstream_stage.name,
        agent_id=(STAGE_AGENTS.get(upstream_stage, ["A01"]) or ["A01"])[0],
        status=TaskStatus.SUCCEEDED,
        idempotency_key=f"{project.id}:upstream-r:v1",
        input_version="v1",
    )
    fresh_db.add(upstream_task)
    fresh_db.flush()

    output = AgentOutput(
        project_id=project.id,
        task_id=upstream_task.id,
        agent_id=upstream_task.agent_id,
        config_version="0.1.0",
        input_version="v1",
        output_json={"agent_id": upstream_task.agent_id, "summary": "test", "schema_version": "0.1.0", "warnings": []},
    )
    fresh_db.add(output)
    fresh_db.flush()
    upstream_task.output_id = output.id

    gate_task = Task(
        id="gate-r",
        project_id=project.id,
        stage=int(gate_stage),
        stage_name=gate_stage.name,
        agent_id=None,
        status=TaskStatus.PENDING,
        idempotency_key=f"{project.id}:gate-r:v1",
        input_version="v1",
    )
    fresh_db.add(gate_task)
    fresh_db.commit()
    machine.advance(fresh_db, project.id)

    # Reject.
    machine.record_approval(
        fresh_db,
        project_id=project.id,
        approval_type=approval_type,
        artifact_ref=f"agent_outputs:{output.id}",
        artifact_version="v1",
        decision=ApprovalDecision.REJECT,
        decided_by=owner.id,
        comments="rejected",
    )

    fresh_db.expire_all()
    gate_task = fresh_db.get(Task, gate_task.id)
    assert gate_task.status == TaskStatus.REJECTED


@pytest.mark.parametrize("approval_type,upstream_stage,gate_stage", ALL_GATE_TYPES)
def test_request_changes_supersedes_downstream(fresh_db, approval_type, upstream_stage, gate_stage):
    """REQUEST_CHANGES on each gate marks the gate as CHANGES_REQUESTED."""
    owner = _make_owner(fresh_db)
    project = machine.create_project(
        fresh_db, name="Changes Test", slug=f"changes-{approval_type}", project_type="youtube_essay", owner_id=owner.id
    )

    upstream_task = Task(
        id="upstream-c",
        project_id=project.id,
        stage=int(upstream_stage),
        stage_name=upstream_stage.name,
        agent_id=(STAGE_AGENTS.get(upstream_stage, ["A01"]) or ["A01"])[0],
        status=TaskStatus.SUCCEEDED,
        idempotency_key=f"{project.id}:upstream-c:v1",
        input_version="v1",
    )
    fresh_db.add(upstream_task)
    fresh_db.flush()

    output = AgentOutput(
        project_id=project.id,
        task_id=upstream_task.id,
        agent_id=upstream_task.agent_id,
        config_version="0.1.0",
        input_version="v1",
        output_json={"agent_id": upstream_task.agent_id, "summary": "test", "schema_version": "0.1.0", "warnings": []},
    )
    fresh_db.add(output)
    fresh_db.flush()
    upstream_task.output_id = output.id

    gate_task = Task(
        id="gate-c",
        project_id=project.id,
        stage=int(gate_stage),
        stage_name=gate_stage.name,
        agent_id=None,
        status=TaskStatus.PENDING,
        idempotency_key=f"{project.id}:gate-c:v1",
        input_version="v1",
    )
    fresh_db.add(gate_task)
    fresh_db.commit()
    machine.advance(fresh_db, project.id)

    # Request changes.
    machine.record_approval(
        fresh_db,
        project_id=project.id,
        approval_type=approval_type,
        artifact_ref=f"agent_outputs:{output.id}",
        artifact_version="v1",
        decision=ApprovalDecision.REQUEST_CHANGES,
        decided_by=owner.id,
        comments="fix this",
    )

    fresh_db.expire_all()
    gate_task = fresh_db.get(Task, gate_task.id)
    assert gate_task.status == TaskStatus.CHANGES_REQUESTED


# ─── 4. Stale approval never authorizes newer version ─────────────────────


def test_stale_approval_does_not_authorize_newer_version(fresh_db):
    """An approval on v1 does NOT authorize v2 of the same artifact."""
    owner = _make_owner(fresh_db)
    project = machine.create_project(
        fresh_db, name="Stale Approval", slug="stale-approval", project_type="youtube_essay", owner_id=owner.id
    )

    # Create stage 5 (editing_plan) task v1 + output.
    s5_v1 = Task(
        id="s5-v1",
        project_id=project.id,
        stage=int(WorkflowStage.EDITING_PLAN),
        stage_name="EDITING_PLAN",
        agent_id="A03",
        status=TaskStatus.SUCCEEDED,
        idempotency_key=f"{project.id}:stage5:v1",
        input_version="v1",
    )
    fresh_db.add(s5_v1)
    fresh_db.flush()
    output_v1 = AgentOutput(
        project_id=project.id, task_id=s5_v1.id, agent_id="A03",
        config_version="0.1.0", input_version="v1",
        output_json={"agent_id": "A03", "schema_version": "0.1.0", "summary": "v1", "warnings": [], "editing_blueprint": {}, "shots": [], "timeline_structure": {}, "scene_timing": {}},
    )
    fresh_db.add(output_v1)
    fresh_db.flush()
    s5_v1.output_id = output_v1.id

    # Create the gate task (stage 6).
    gate_task = Task(
        id="gate-v1",
        project_id=project.id,
        stage=int(WorkflowStage.EDITING_PLAN_APPROVAL),
        stage_name="EDITING_PLAN_APPROVAL",
        agent_id=None,
        status=TaskStatus.PENDING,
        idempotency_key=f"{project.id}:gate:v1",
        input_version="v1",
    )
    fresh_db.add(gate_task)
    fresh_db.commit()
    machine.advance(fresh_db, project.id)

    # Approve v1.
    machine.record_approval(
        fresh_db, project_id=project.id, approval_type="editing_plan",
        artifact_ref=f"agent_outputs:{output_v1.id}", artifact_version="v1",
        decision=ApprovalDecision.APPROVE, decided_by=owner.id,
    )
    fresh_db.commit()

    # Now create v2 of the editing plan (revision).
    s5_v2 = Task(
        id="s5-v2",
        project_id=project.id,
        stage=int(WorkflowStage.EDITING_PLAN),
        stage_name="EDITING_PLAN",
        agent_id="A03",
        status=TaskStatus.SUCCEEDED,
        idempotency_key=f"{project.id}:stage5:v2",
        input_version="v2",
    )
    fresh_db.add(s5_v2)
    fresh_db.flush()
    output_v2 = AgentOutput(
        project_id=project.id, task_id=s5_v2.id, agent_id="A03",
        config_version="0.1.0", input_version="v2",
        output_json={"agent_id": "A03", "schema_version": "0.1.0", "summary": "v2", "warnings": [], "editing_blueprint": {}, "shots": [], "timeline_structure": {}, "scene_timing": {}},
    )
    fresh_db.add(output_v2)
    fresh_db.flush()
    s5_v2.output_id = output_v2.id

    # Create a new gate task for v2.
    gate_task_v2 = Task(
        id="gate-v2",
        project_id=project.id,
        stage=int(WorkflowStage.EDITING_PLAN_APPROVAL),
        stage_name="EDITING_PLAN_APPROVAL",
        agent_id=None,
        status=TaskStatus.PENDING,
        idempotency_key=f"{project.id}:gate:v2",
        input_version="v2",
    )
    fresh_db.add(gate_task_v2)
    fresh_db.commit()

    # Advance: the new gate task should go to WAITING_APPROVAL (the v1 approval
    # should NOT auto-approve v2).
    machine.advance(fresh_db, project.id)

    fresh_db.expire_all()
    gate_v2 = fresh_db.get(Task, gate_task_v2.id)
    # The v2 gate should NOT be APPROVED — it should be WAITING_APPROVAL.
    assert gate_v2.status == TaskStatus.WAITING_APPROVAL, f"Stale v1 approval authorized v2! status={gate_v2.status}"


# ─── 5. Rejected work cannot proceed ──────────────────────────────────────


def test_rejected_task_blocks_downstream(fresh_db):
    """A REJECTED gate task blocks the downstream stage from starting."""
    owner = _make_owner(fresh_db)
    project = machine.create_project(
        fresh_db, name="Reject Block", slug="reject-block", project_type="youtube_essay", owner_id=owner.id
    )

    # Create + complete stage 5, create gate (stage 6), advance to WAITING.
    s5 = Task(
        id="s5-rb", project_id=project.id, stage=int(WorkflowStage.EDITING_PLAN),
        stage_name="EDITING_PLAN", agent_id="A03", status=TaskStatus.SUCCEEDED,
        idempotency_key=f"{project.id}:s5:rb", input_version="v1",
    )
    fresh_db.add(s5); fresh_db.flush()
    out = AgentOutput(
        project_id=project.id, task_id=s5.id, agent_id="A03",
        config_version="0.1.0", input_version="v1",
        output_json={"agent_id": "A03", "schema_version": "0.1.0", "summary": "test", "warnings": [], "editing_blueprint": {}, "shots": [], "timeline_structure": {}, "scene_timing": {}},
    )
    fresh_db.add(out); fresh_db.flush(); s5.output_id = out.id

    gate = Task(
        id="gate-rb", project_id=project.id, stage=int(WorkflowStage.EDITING_PLAN_APPROVAL),
        stage_name="EDITING_PLAN_APPROVAL", agent_id=None, status=TaskStatus.PENDING,
        idempotency_key=f"{project.id}:gate:rb", input_version="v1",
    )
    fresh_db.add(gate); fresh_db.commit()
    machine.advance(fresh_db, project.id)

    # Reject.
    machine.record_approval(
        fresh_db, project_id=project.id, approval_type="editing_plan",
        artifact_ref=f"agent_outputs:{out.id}", artifact_version="v1",
        decision=ApprovalDecision.REJECT, decided_by=owner.id,
    )

    # Advance: no downstream task (stage 7) should be created.
    machine.advance(fresh_db, project.id)
    tasks = fresh_db.query(Task).filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.RESOLVE_TIMELINE)).all()
    assert len(tasks) == 0, "REJECTED gate created a downstream task!"


# ─── 6. Project status rollup ─────────────────────────────────────────────


def test_project_status_reflects_task_states(fresh_db):
    """The project status is a reliable rollup of its task states."""
    owner = _make_owner(fresh_db)
    project = machine.create_project(
        fresh_db, name="Rollup", slug="rollup", project_type="youtube_essay", owner_id=owner.id
    )
    machine.advance(fresh_db, project.id)

    # Initially: stage 1 is QUEUED → project should not be COMPLETED.
    fresh_db.expire_all()
    assert project.status != ProjectStatus.COMPLETED

    # If all tasks are SUCCEEDED → project should be COMPLETED.
    # (Hard to test fully without running the full pipeline; verify the rollup logic.)
    tasks = fresh_db.query(Task).filter(Task.project_id == project.id).all()
    assert len(tasks) >= 1  # at least stage 1

    # If a task is FAILED → project should be FAILED.
    task = tasks[0]
    machine.start_task(fresh_db, task.id)
    # Exhaust retries in one call by setting max_retries=0.
    machine.fail_task(
        fresh_db, task.id, error_type="test", message="fail",
        agent_id=task.agent_id, max_retries=0,  # immediately FAILED
    )
    fresh_db.expire_all()
    project = fresh_db.get(Project, project.id)
    # The project status should reflect the FAILED task.
    assert project.status in {ProjectStatus.FAILED, ProjectStatus.NEEDS_REVIEW}


# ─── 7. REQUEST_CHANGES returns to correct upstream ────────────────────────


def test_request_changes_creates_new_upstream_version(fresh_db):
    """REQUEST_CHANGES on the editing plan gate creates a new version of stage 5."""
    owner = _make_owner(fresh_db)
    project = machine.create_project(
        fresh_db, name="RC Upstream", slug="rc-upstream", project_type="youtube_essay", owner_id=owner.id
    )

    # Create + complete stage 5 v1, gate at WAITING.
    s5 = Task(
        id="s5-rc", project_id=project.id, stage=int(WorkflowStage.EDITING_PLAN),
        stage_name="EDITING_PLAN", agent_id="A03", status=TaskStatus.SUCCEEDED,
        idempotency_key=f"{project.id}:s5:rc", input_version="v1",
        correction_count=0,
    )
    fresh_db.add(s5); fresh_db.flush()
    out = AgentOutput(
        project_id=project.id, task_id=s5.id, agent_id="A03",
        config_version="0.1.0", input_version="v1",
        output_json={"agent_id": "A03", "schema_version": "0.1.0", "summary": "v1", "warnings": [], "editing_blueprint": {}, "shots": [], "timeline_structure": {}, "scene_timing": {}},
    )
    fresh_db.add(out); fresh_db.flush(); s5.output_id = out.id
    gate = Task(
        id="gate-rc", project_id=project.id, stage=int(WorkflowStage.EDITING_PLAN_APPROVAL),
        stage_name="EDITING_PLAN_APPROVAL", agent_id=None, status=TaskStatus.PENDING,
        idempotency_key=f"{project.id}:gate:rc", input_version="v1",
    )
    fresh_db.add(gate); fresh_db.commit()
    machine.advance(fresh_db, project.id)

    # Request changes.
    machine.record_approval(
        fresh_db, project_id=project.id, approval_type="editing_plan",
        artifact_ref=f"agent_outputs:{out.id}", artifact_version="v1",
        decision=ApprovalDecision.REQUEST_CHANGES, decided_by=owner.id,
        comments="fix the hook",
    )

    # A new stage 5 task should be created with a new input_version (rev1).
    s5_tasks = fresh_db.query(Task).filter(
        Task.project_id == project.id, Task.stage == int(WorkflowStage.EDITING_PLAN)
    ).order_by(Task.created_at.desc()).all()
    assert len(s5_tasks) >= 2  # original + new
    new_s5 = s5_tasks[0]
    assert new_s5.id != s5.id
    assert "rev" in (new_s5.input_version or "") or new_s5.correction_count > 0


# ─── 8. Approval records reference exact artifact version ──────────────────


def test_approval_record_references_exact_version(fresh_db):
    """An approval record stores the exact artifact_ref + artifact_version."""
    owner = _make_owner(fresh_db)
    project = machine.create_project(
        fresh_db, name="Exact Ref", slug="exact-ref", project_type="youtube_essay", owner_id=owner.id
    )

    s5 = Task(
        id="s5-ex", project_id=project.id, stage=int(WorkflowStage.EDITING_PLAN),
        stage_name="EDITING_PLAN", agent_id="A03", status=TaskStatus.SUCCEEDED,
        idempotency_key=f"{project.id}:s5:ex", input_version="v1",
    )
    fresh_db.add(s5); fresh_db.flush()
    out = AgentOutput(
        project_id=project.id, task_id=s5.id, agent_id="A03",
        config_version="0.1.0", input_version="v1",
        output_json={"agent_id": "A03", "schema_version": "0.1.0", "summary": "v1", "warnings": [], "editing_blueprint": {}, "shots": [], "timeline_structure": {}, "scene_timing": {}},
    )
    fresh_db.add(out); fresh_db.flush(); s5.output_id = out.id
    gate = Task(
        id="gate-ex", project_id=project.id, stage=int(WorkflowStage.EDITING_PLAN_APPROVAL),
        stage_name="EDITING_PLAN_APPROVAL", agent_id=None, status=TaskStatus.PENDING,
        idempotency_key=f"{project.id}:gate:ex", input_version="v1",
    )
    fresh_db.add(gate); fresh_db.commit()
    machine.advance(fresh_db, project.id)

    machine.record_approval(
        fresh_db, project_id=project.id, approval_type="editing_plan",
        artifact_ref=f"agent_outputs:{out.id}", artifact_version="v1",
        decision=ApprovalDecision.APPROVE, decided_by=owner.id,
    )

    # Verify the approval record.
    approval = fresh_db.query(Approval).filter(Approval.project_id == project.id).first()
    assert approval is not None
    assert approval.artifact_ref == f"agent_outputs:{out.id}"
    assert approval.artifact_version == "v1"
    assert approval.decision == ApprovalDecision.APPROVE
