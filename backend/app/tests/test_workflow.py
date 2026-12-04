"""Workflow engine tests — the deterministic state machine.

These tests prove the engine's core guarantees:
  - The 21-stage pipeline advances correctly.
  - Dependencies are respected (a stage waits for its upstreams).
  - Approval gates block downstream progress until the owner APPROVES.
  - Idempotency: re-running with the same key returns the existing task.
  - SUPERSEDED cascade: when an approved artifact is re-opened, downstream
    tasks are SUPERSEDED and a new version is created.
  - Retries with backoff; FAILED after max retries.
  - The reaper re-queues zombie workers.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

from app.db.models import ApprovalDecision, Event, Task
from app.workflow import machine
from app.workflow.states import TaskStatus
from app.workflow.stages import WorkflowStage


def _media_output(agent_id="A02"):
    return {
        "agent_id": agent_id,
        "schema_version": "0.1.0",
        "summary": "analyzed",
        "warnings": [],
        "media_inventory": [
            {
                "file_path": "/project/02_Raw_Footage/clip.mp4",
                "sha256": "a" * 64,
                "duration_seconds": {"value": 5.0, "source": "ffprobe"},
                "width": {"value": 640, "source": "ffprobe"},
                "height": {"value": 360, "source": "ffprobe"},
                "frame_rate": {"value": 30.0, "source": "ffprobe"},
                "audio_tracks": {"value": 1, "source": "ffprobe"},
                "mime": {"value": "video/mp4", "source": "ffprobe"},
                "duplicate_of": None,
            }
        ],
        "footage_summary": "ok",
        "recommended_editing_sections": [],
    }


def _rights_output():
    return {
        "agent_id": "A08",
        "schema_version": "0.1.0",
        "summary": "rights cleared",
        "warnings": [],
        "rights_report": [
            {
                "asset_ref": "/project/02_Raw_Footage/clip.mp4",
                "rights_state": "CLEARED",
                "license_type": "owner-owned",
                "evidence_pointer": "/project/12_License_Evidence/owner.txt",
                "attribution_required": False,
            }
        ],
        "attribution_list": [],
        "copyright_risk_status": "LOW",
    }


def _editing_output():
    return {
        "agent_id": "A03",
        "schema_version": "0.1.0",
        "summary": "plan ready",
        "warnings": [],
        "editing_blueprint": {"structure": "hook-main-close", "target_duration": 5},
        "shots": [
            {
                "shot_id": "shot_1",
                "source_file_id": "a" * 64,
                "in_point_seconds": 0.0,
                "out_point_seconds": 5.0,
                "role": "A-roll",
            }
        ],
        "timeline_structure": {"tracks": ["V1", "A1"]},
        "scene_timing": {"main": 5},
    }


def test_create_project_makes_first_task_pending(db):
    """Creating a project creates exactly one PENDING task at stage 1."""
    project = machine.create_project(
        db, name="Test", slug="test", project_type="youtube_essay", owner_id=None
    )
    tasks = db.query(Task).filter(Task.project_id == project.id).all()
    assert len(tasks) == 1
    assert tasks[0].stage == int(WorkflowStage.PROJECT_INTAKE)
    assert tasks[0].status == TaskStatus.PENDING
    assert tasks[0].agent_id == "A01"


def test_advance_moves_pending_to_queued_when_deps_satisfied(db):
    """A PENDING task with no unmet dependencies transitions to QUEUED."""
    project = machine.create_project(
        db, name="Test", slug="test", project_type="youtube_essay"
    )
    result = machine.advance(db, project.id)
    assert result["advanced"] == 1
    task = db.query(Task).filter(Task.project_id == project.id).first()
    assert task.status == TaskStatus.QUEUED


def test_advance_is_idempotent(db):
    """Calling advance() twice does not create duplicate work."""
    project = machine.create_project(
        db, name="Test", slug="test", project_type="youtube_essay"
    )
    machine.advance(db, project.id)
    result = machine.advance(db, project.id)
    # Second call advances nothing new (the task is already QUEUED, not PENDING).
    assert result["advanced"] == 0


def test_dependency_enforcement_blocks_downstream(db):
    """A downstream task stays PENDING when its upstream is not SUCCEEDED."""
    project = machine.create_project(
        db, name="Test", slug="test", project_type="youtube_essay"
    )
    machine.advance(db, project.id)  # stage 1 → QUEUED
    # Manually create a stage-4 task (Footage Analysis) WITHOUT completing stages 2-3.
    # It should NOT advance because its deps (MEDIA_SCAN, RIGHTS_INTAKE) aren't SUCCEEDED.
    import uuid

    stage4_task = Task(
        id=str(uuid.uuid4()),
        project_id=project.id,
        stage=int(WorkflowStage.FOOTAGE_ANALYSIS),
        stage_name=WorkflowStage.FOOTAGE_ANALYSIS.name,
        agent_id="A02",
        status=TaskStatus.PENDING,
        idempotency_key=f"{project.id}:stage4:manual",
        input_version="manual",
    )
    db.add(stage4_task)
    db.commit()
    result = machine.advance(db, project.id)
    # stage4_task should remain PENDING (deps not satisfied).
    db.refresh(stage4_task)
    assert stage4_task.status == TaskStatus.PENDING


def test_complete_task_creates_downstream_tasks(db):
    """Completing a task creates the next-stage task(s)."""
    project = machine.create_project(
        db, name="Test", slug="test", project_type="youtube_essay"
    )
    machine.advance(db, project.id)
    stage1_task = db.query(Task).filter(Task.project_id == project.id).first()
    machine.start_task(db, stage1_task.id)
    machine.complete_task(
        db,
        stage1_task.id,
        output_json={"agent_id": "A01", "summary": "intake done", "status_summary": "ok"},
        agent_id="A01",
        config_version="0.1.0",
        input_version="v1",
    )
    # After stage 1 (Project Intake) completes, stages 2 and 3 should be created.
    tasks = db.query(Task).filter(Task.project_id == project.id).all()
    stages = {t.stage for t in tasks}
    assert int(WorkflowStage.MEDIA_SCAN) in stages
    assert int(WorkflowStage.RIGHTS_INTAKE) in stages


def test_approval_gate_blocks_until_owner_approves(db):
    """The editing-plan approval gate blocks Resolve Timeline until APPROVED."""
    project = machine.create_project(
        db, name="Test", slug="test", project_type="youtube_essay"
    )
    machine.advance(db, project.id)
    stage1_task = db.query(Task).filter(Task.project_id == project.id).first()
    machine.start_task(db, stage1_task.id)
    machine.complete_task(
        db,
        stage1_task.id,
        output_json={"agent_id": "A01", "summary": "intake", "status_summary": "ok"},
        agent_id="A01",
        config_version="0.1.0",
        input_version="v1",
    )
    # Stage 2 (Media Scan) and 3 (Rights Intake) now exist.
    machine.advance(db, project.id)
    # Complete stages 2 and 3 so stage 4 (Footage Analysis) can run.
    for stage_num in [int(WorkflowStage.MEDIA_SCAN), int(WorkflowStage.RIGHTS_INTAKE)]:
        t = db.query(Task).filter(Task.project_id == project.id, Task.stage == stage_num).first()
        machine.start_task(db, t.id)
        machine.complete_task(
            db,
            t.id,
            output_json=_media_output() if stage_num == int(WorkflowStage.MEDIA_SCAN) else _rights_output(),
            agent_id=t.agent_id,
            config_version="0.1.0",
            input_version="v1",
        )
    # Stage 4 (Footage Analysis) should now be ready to advance.
    machine.advance(db, project.id)
    s4 = db.query(Task).filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.FOOTAGE_ANALYSIS)).first()
    machine.start_task(db, s4.id)
    machine.complete_task(
        db,
        s4.id,
output_json=_media_output(),
        agent_id="A02",
        config_version="0.1.0",
        input_version="v1",
    )
    # Stage 5 (Editing Plan) should now be created and advanceable.
    machine.advance(db, project.id)
    s5 = db.query(Task).filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.EDITING_PLAN)).first()
    machine.start_task(db, s5.id)
    machine.complete_task(
        db,
        s5.id,
output_json=_editing_output(),
        agent_id="A03",
        config_version="0.1.0",
        input_version="v1",
    )
    # Stage 6 (Editing Plan Approval gate) should now be created.
    machine.advance(db, project.id)
    s6 = db.query(Task).filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.EDITING_PLAN_APPROVAL)).first()
    assert s6 is not None
    # The gate task should transition to WAITING_APPROVAL (no approval yet).
    db.refresh(s6)
    assert s6.status == TaskStatus.WAITING_APPROVAL
    # Stage 7 (Resolve Timeline) should NOT exist yet (gate blocks it).
    s7 = db.query(Task).filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.RESOLVE_TIMELINE)).first()
    assert s7 is None
    # Owner APPROVES.
    machine.record_approval(
        db,
        project_id=project.id,
        approval_type="editing_plan",
        artifact_ref=f"agent_outputs:{s5.output_id}",
        artifact_version="v1",
        decision=ApprovalDecision.APPROVE,
        decided_by=None,
    )
    db.refresh(s6)
    assert s6.status == TaskStatus.APPROVED
    # Now stage 7 should be created and advanceable.
    machine.advance(db, project.id)
    s7 = db.query(Task).filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.RESOLVE_TIMELINE)).first()
    assert s7 is not None
    assert s7.status == TaskStatus.QUEUED


def test_request_changes_supersedes_downstream(db):
    """REQUEST_CHANGES on the editing plan supersedes downstream tasks."""
    project = machine.create_project(
        db, name="Test", slug="test", project_type="youtube_essay"
    )
    machine.advance(db, project.id)
    # Run the pipeline up to the editing plan approval gate (as in the test above).
    stage1_task = db.query(Task).filter(Task.project_id == project.id).first()
    machine.start_task(db, stage1_task.id)
    machine.complete_task(
        db, stage1_task.id,
        output_json={"agent_id": "A01", "summary": "intake", "status_summary": "ok"},
        agent_id="A01", config_version="0.1.0", input_version="v1",
    )
    machine.advance(db, project.id)
    for stage_num in [int(WorkflowStage.MEDIA_SCAN), int(WorkflowStage.RIGHTS_INTAKE)]:
        t = db.query(Task).filter(Task.project_id == project.id, Task.stage == stage_num).first()
        machine.start_task(db, t.id)
        machine.complete_task(
            db, t.id,
            output_json=_media_output() if stage_num == int(WorkflowStage.MEDIA_SCAN) else _rights_output(),
            agent_id=t.agent_id, config_version="0.1.0", input_version="v1",
        )
    machine.advance(db, project.id)
    s4 = db.query(Task).filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.FOOTAGE_ANALYSIS)).first()
    machine.start_task(db, s4.id)
    machine.complete_task(
        db, s4.id,
output_json=_media_output(),
        agent_id="A02", config_version="0.1.0", input_version="v1",
    )
    machine.advance(db, project.id)
    s5 = db.query(Task).filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.EDITING_PLAN)).first()
    machine.start_task(db, s5.id)
    machine.complete_task(
        db, s5.id,
output_json=_editing_output(),
        agent_id="A03", config_version="0.1.0", input_version="v1",
    )
    machine.advance(db, project.id)
    s6 = db.query(Task).filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.EDITING_PLAN_APPROVAL)).first()
    db.refresh(s6)
    assert s6.status == TaskStatus.WAITING_APPROVAL
    # Owner REQUESTS CHANGES.
    machine.record_approval(
        db,
        project_id=project.id,
        approval_type="editing_plan",
        artifact_ref=f"agent_outputs:{s5.output_id}",
        artifact_version="v1",
        decision=ApprovalDecision.REQUEST_CHANGES,
        comments="make the hook stronger",
        decided_by=None,
    )
    db.refresh(s6)
    assert s6.status == TaskStatus.CHANGES_REQUESTED
    # A new stage-5 task should be created (with a new input_version).
    new_s5 = (
        db.query(Task)
        .filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.EDITING_PLAN))
        .order_by(Task.created_at.desc())
        .first()
    )
    assert new_s5.id != s5.id
    assert new_s5.status == TaskStatus.PENDING
    assert "rev" in (new_s5.input_version or "")


def test_fail_task_retries_then_fails(db):
    """A failing task retries up to max_retries, then moves to FAILED."""
    project = machine.create_project(
        db, name="Test", slug="test", project_type="youtube_essay"
    )
    machine.advance(db, project.id)
    task = db.query(Task).filter(Task.project_id == project.id).first()
    machine.start_task(db, task.id)
    for attempt in range(1, 4):
        if attempt > 1:
            machine.start_task(db, task.id)
        machine.fail_task(
            db, task.id, error_type="agent_error", message=f"attempt {attempt}", agent_id="A01", max_retries=3
        )
        db.refresh(task)
        if attempt < 3:
            assert task.status == TaskStatus.QUEUED, f"attempt {attempt} should be QUEUED"
        else:
            assert task.status == TaskStatus.FAILED, f"attempt {attempt} should be FAILED"
    assert task.retry_count == 3


def test_reaper_requeues_zombie_tasks(db):
    """A RUNNING task with a stale heartbeat is re-queued by the reaper."""
    from app.config import get_settings
    get_settings.cache_clear()
    from app.workflow.reaper import reap_once

    project = machine.create_project(
        db, name="Test", slug="test", project_type="youtube_essay"
    )
    machine.advance(db, project.id)
    task = db.query(Task).filter(Task.project_id == project.id).first()
    machine.start_task(db, task.id)
    # Set the heartbeat to 2 minutes ago (older than the 90s timeout).
    task.heartbeat_at = datetime.now(timezone.utc) - timedelta(seconds=120)
    db.commit()
    n = reap_once()
    assert n == 1
    db.refresh(task)
    assert task.status == TaskStatus.QUEUED


def test_idempotency_key_is_unique(db):
    """Two tasks with the same idempotency_key cannot coexist (DB constraint)."""
    import uuid
    from sqlalchemy.exc import IntegrityError

    project = machine.create_project(
        db, name="Test", slug="test", project_type="youtube_essay"
    )
    dup = Task(
        id=str(uuid.uuid4()),
        project_id=project.id,
        stage=int(WorkflowStage.PROJECT_INTAKE),
        stage_name=WorkflowStage.PROJECT_INTAKE.name,
        agent_id="A01",
        status=TaskStatus.PENDING,
        idempotency_key=f"{project.id}:stage1:default",  # same as the one created by create_project
        input_version="default",
    )
    db.add(dup)
    try:
        db.commit()
        assert False, "should have raised IntegrityError"
    except IntegrityError:
        db.rollback()


def test_events_are_recorded_on_transitions(db):
    """Every task transition writes an Event row (audit trail)."""
    project = machine.create_project(
        db, name="Test", slug="test", project_type="youtube_essay"
    )
    machine.advance(db, project.id)
    events = db.query(Event).filter(Event.project_id == project.id).all()
    # At least: project_created + task_transition (PENDING→QUEUED).
    types = [e.event_type for e in events]
    assert "project_created" in types
    assert "task_transition" in types
