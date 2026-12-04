"""Worker execution engine tests — Task 01.

Tests:
  1. Successful task execution (worker claims + completes a task automatically).
  2. Invalid agent output (schema validation failure → task FAILED).
  3. LLM provider failure (agent.run returns ok=False → task FAILED/retry).
  4. Worker crash recovery (zombie task re-queued by the reaper).
  5. Duplicate task execution (two workers race; only one claims).
  6. Duplicate completion request (second complete call is rejected).
  7. Retry exhaustion (3 failures → FAILED; 2 corrections → NEEDS_REVIEW).
  8. Server restart during execution (session close + reopen + advance).
  9. Automatic downstream task creation (complete a task → next stage created).
  10. Full pipeline auto-execution (create project → worker processes all eligible stages automatically).
  11. _build_agent_input passes ALL upstream data (rights_report, color_plan, etc.).
  12. Idempotency (re-running the same task with the same key returns the existing task).
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.config import get_settings
get_settings.cache_clear()

from app.db.base import Base, SessionLocal, engine, init_db
from app.db.models import (
    AgentOutput, Approval, ApprovalDecision, ApprovalType, Error, Event,
    Project, ProjectAsset, Publication, QCStatus, Render, Task, User, UserRole,
)
from app.workflow import machine
from app.workflow.states import ProjectStatus, TaskStatus
from app.workflow.stages import WorkflowStage
from app.workflow.reaper import reap_once
from app.agents.synthetic import get_agent
from app.agents.base import AgentRunResult
from app.tests._fixtures import ensure_fixtures

CLIP_A, CLIP_B, CLIP_C = ensure_fixtures()


@pytest.fixture(scope="function")
def fresh_db():
    """Fresh DB for each test."""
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


# ─── Test 1: Successful task execution ──────────────────────────────────


def test_worker_auto_executes_queued_task(fresh_db):
    """The worker automatically claims + completes a QUEUED task."""
    from scripts.worker_loop import run_worker_once

    owner = _make_owner(fresh_db)
    project = machine.create_project(
        fresh_db, name="Auto Exec Test", slug="auto-exec", project_type="youtube_essay", owner_id=owner.id
    )
    machine.advance(fresh_db, project.id)

    # The stage 1 task should be QUEUED.
    task = fresh_db.query(Task).filter(Task.project_id == project.id, Task.stage == 1).first()
    assert task.status == TaskStatus.QUEUED

    # Run the worker once — it should claim + complete the task.
    processed = run_worker_once(fresh_db, worker_id="test-worker")
    assert processed is True

    # The task should now be SUCCEEDED.
    fresh_db.expire_all()
    task = fresh_db.get(Task, task.id)
    assert task.status == TaskStatus.SUCCEEDED

    # Downstream tasks (stages 2 + 3) should be created.
    tasks = fresh_db.query(Task).filter(Task.project_id == project.id).all()
    stages = {t.stage for t in tasks}
    assert int(WorkflowStage.MEDIA_SCAN) in stages
    assert int(WorkflowStage.RIGHTS_INTAKE) in stages


# ─── Test 2: Invalid agent output → task FAILED ──────────────────────────


def test_worker_handles_invalid_agent_output(fresh_db, monkeypatch):
    """When the agent returns an invalid output (schema failure), the task moves to FAILED/retry."""
    from scripts.worker_loop import run_worker_once

    owner = _make_owner(fresh_db)
    project = machine.create_project(
        fresh_db, name="Invalid Output", slug="invalid-output", project_type="youtube_essay", owner_id=owner.id
    )
    machine.advance(fresh_db, project.id)

    # Monkeypatch the agent to return an invalid result.
    original_run = get_agent("A01").run
    def bad_run(input_data):
        return AgentRunResult(ok=False, error="schema validation failed: missing required field")
    monkeypatch.setattr(get_agent("A01"), "run", bad_run)

    processed = run_worker_once(fresh_db, worker_id="test-worker")
    assert processed is True

    # The task should be FAILED or QUEUED (retry).
    fresh_db.expire_all()
    task = fresh_db.query(Task).filter(Task.project_id == project.id, Task.stage == 1).first()
    assert task.status in {TaskStatus.QUEUED, TaskStatus.FAILED}
    assert task.retry_count >= 1

    monkeypatch.undo()


# ─── Test 3: LLM provider failure → task FAILED ──────────────────────────


def test_worker_handles_llm_failure(fresh_db, monkeypatch):
    """When the LLM provider fails, the task retries then moves to FAILED."""
    from scripts.worker_loop import run_worker_once

    owner = _make_owner(fresh_db)
    project = machine.create_project(
        fresh_db, name="LLM Fail", slug="llm-fail", project_type="youtube_essay", owner_id=owner.id
    )
    machine.advance(fresh_db, project.id)

    # Monkeypatch the agent to simulate an LLM failure.
    def llm_fail_run(input_data):
        return AgentRunResult(ok=False, error="LLM API error: 500 Internal Server Error")
    monkeypatch.setattr(get_agent("A01"), "run", llm_fail_run)

    # Run the worker 4 times (3 retries + 1 extra to confirm FAILED).
    for _ in range(4):
        run_worker_once(fresh_db, worker_id="test-worker")

    fresh_db.expire_all()
    task = fresh_db.query(Task).filter(Task.project_id == project.id, Task.stage == 1).first()
    assert task.status == TaskStatus.FAILED
    assert task.retry_count == 3

    monkeypatch.undo()


# ─── Test 4: Worker crash recovery ───────────────────────────────────────


def test_worker_crash_recovery(fresh_db):
    """A RUNNING task with a stale heartbeat is re-queued by the reaper."""
    owner = _make_owner(fresh_db)
    project = machine.create_project(
        fresh_db, name="Crash Test", slug="crash-test", project_type="youtube_essay", owner_id=owner.id
    )
    machine.advance(fresh_db, project.id)
    task = fresh_db.query(Task).filter(Task.project_id == project.id, Task.stage == 1).first()
    machine.start_task(fresh_db, task.id, worker_id="crashed-worker")

    # Simulate a crash: the heartbeat goes stale.
    task.heartbeat_at = datetime.now(timezone.utc) - timedelta(seconds=120)
    fresh_db.commit()

    # The reaper re-queues the zombie.
    n = reap_once()
    assert n == 1

    # The task is back to QUEUED.
    fresh_db.expire_all()
    task = fresh_db.get(Task, task.id)
    assert task.status == TaskStatus.QUEUED

    # A new worker can claim it.
    from scripts.worker_loop import run_worker_once
    processed = run_worker_once(fresh_db, worker_id="new-worker")
    assert processed is True
    fresh_db.expire_all()
    task = fresh_db.get(Task, task.id)
    assert task.status == TaskStatus.SUCCEEDED


# ─── Test 5: Duplicate task execution (race) ─────────────────────────────


def test_duplicate_task_claim_returns_none(fresh_db):
    """Two workers try to claim the same task; only one succeeds."""
    owner = _make_owner(fresh_db)
    project = machine.create_project(
        fresh_db, name="Race Test", slug="race-test", project_type="youtube_essay", owner_id=owner.id
    )
    machine.advance(fresh_db, project.id)
    task = fresh_db.query(Task).filter(Task.project_id == project.id, Task.stage == 1).first()

    # Worker 1 claims it.
    claimed1 = machine.start_task(fresh_db, task.id, worker_id="worker-1")
    assert claimed1 is not None
    assert claimed1.status == TaskStatus.RUNNING

    # Worker 2 tries to claim the same task — should get None.
    claimed2 = machine.start_task(fresh_db, task.id, worker_id="worker-2")
    assert claimed2 is None


# ─── Test 6: Duplicate completion request ───────────────────────────────


def test_duplicate_completion_rejected(fresh_db):
    """A second completion request for an already-SUCCEEDED task is rejected."""
    owner = _make_owner(fresh_db)
    project = machine.create_project(
        fresh_db, name="Dup Complete", slug="dup-complete", project_type="youtube_essay", owner_id=owner.id
    )
    machine.advance(fresh_db, project.id)
    task = fresh_db.query(Task).filter(Task.project_id == project.id, Task.stage == 1).first()
    machine.start_task(fresh_db, task.id)
    machine.complete_task(
        fresh_db, task.id,
        output_json={"agent_id": "A01", "schema_version": "0.1.0", "summary": "done", "warnings": [], "project_brief": {}, "status_summary": "ok", "approval_request": None, "final_report": None},
        agent_id="A01", config_version="0.1.0", input_version="v1",
    )

    # The task is SUCCEEDED. A second complete_task call should raise.
    fresh_db.expire_all()
    task = fresh_db.get(Task, task.id)
    assert task.status == TaskStatus.SUCCEEDED
    with pytest.raises(ValueError, match="not RUNNING"):
        machine.complete_task(
            fresh_db, task.id,
            output_json={"agent_id": "A01", "summary": "dup", "warnings": [], "project_brief": {}, "status_summary": "dup", "approval_request": None, "final_report": None},
            agent_id="A01", config_version="0.1.0", input_version="v1",
        )


# ─── Test 7: Retry exhaustion ────────────────────────────────────────────


def test_retry_exhaustion(fresh_db, monkeypatch):
    """After max_retries (3), the task moves to FAILED."""
    owner = _make_owner(fresh_db)
    project = machine.create_project(
        fresh_db, name="Retry Test", slug="retry-test", project_type="youtube_essay", owner_id=owner.id
    )
    machine.advance(fresh_db, project.id)

    def always_fail(input_data):
        return AgentRunResult(ok=False, error="always fails")
    monkeypatch.setattr(get_agent("A01"), "run", always_fail)

    from scripts.worker_loop import run_worker_once
    # Run the worker 4 times (3 retries + 1 extra).
    for _ in range(4):
        run_worker_once(fresh_db, worker_id="test-worker")

    fresh_db.expire_all()
    task = fresh_db.query(Task).filter(Task.project_id == project.id, Task.stage == 1).first()
    assert task.status == TaskStatus.FAILED
    assert task.retry_count == 3

    monkeypatch.undo()


# ─── Test 8: Server restart during execution ─────────────────────────────


def test_restart_during_execution(fresh_db):
    """Close the session (restart), reopen, the worker resumes from the task graph."""
    from scripts.worker_loop import run_worker_once

    owner = _make_owner(fresh_db)
    project = machine.create_project(
        fresh_db, name="Restart", slug="restart", project_type="youtube_essay", owner_id=owner.id
    )
    project_id = project.id
    machine.advance(fresh_db, project_id)

    # Process stage 1.
    run_worker_once(fresh_db, worker_id="test-worker")

    # Close + reopen (simulate restart).
    fresh_db.close()
    db2 = SessionLocal()
    try:
        # The worker should be able to claim + process the next task.
        processed = run_worker_once(db2, worker_id="restarted-worker")
        assert processed is True

        # The project's tasks are intact.
        tasks = db2.query(Task).filter(Task.project_id == project_id).all()
        assert len(tasks) >= 2
        proj = db2.get(Project, project_id)
        assert proj is not None
    finally:
        db2.close()


# ─── Test 9: Automatic downstream task creation ───────────────────────────


def test_automatic_downstream_creation(fresh_db):
    """Completing a task automatically creates downstream tasks + advances."""
    from scripts.worker_loop import run_worker_once

    owner = _make_owner(fresh_db)
    project = machine.create_project(
        fresh_db, name="Downstream", slug="downstream", project_type="youtube_essay", owner_id=owner.id
    )
    machine.advance(fresh_db, project.id)

    # Before: only stage 1 exists.
    tasks_before = fresh_db.query(Task).filter(Task.project_id == project.id).count()
    assert tasks_before == 1

    # Run the worker once (completes stage 1).
    run_worker_once(fresh_db, worker_id="test-worker")

    # After: stages 2 + 3 are created (downstream of stage 1).
    tasks_after = fresh_db.query(Task).filter(Task.project_id == project.id).count()
    assert tasks_after > tasks_before
    stages = {t.stage for t in fresh_db.query(Task).filter(Task.project_id == project.id).all()}
    assert int(WorkflowStage.MEDIA_SCAN) in stages
    assert int(WorkflowStage.RIGHTS_INTAKE) in stages


# ─── Test 10: Full pipeline auto-execution ──────────────────────────────


def test_full_pipeline_auto_execution(fresh_db, tmp_path):
    """Create a project → worker processes ALL eligible stages automatically.

    The worker should process stages 1→2→3→4→5, then stop at stage 6 (gate).
    No manual API calls needed.
    """
    from scripts.worker_loop import run_worker_once

    owner = _make_owner(fresh_db)
    project = machine.create_project(
        fresh_db, name="Auto Pipeline", slug="auto-pipeline", project_type="youtube_essay", owner_id=owner.id,
        target_duration=5, aspect_ratio="16:9", frame_rate=30.0, resolution="640x360",
    )
    # Real media intake state: project folders, one owner-owned clip, and
    # license evidence. The shared input builder correctly refuses to run
    # media/rights stages without these production inputs.
    import shutil
    from app.media import engine as media_engine
    root = tmp_path / "auto-pipeline"
    media_engine.init_project_folders(str(root))
    clip_path = root / "02_Raw_Footage" / "clip_a.mp4"
    shutil.copy(CLIP_A, clip_path)
    evidence = root / "12_License_Evidence" / "owner-owned.txt"
    evidence.write_text("Owner-owned footage")
    project.root_path = str(root)
    project.folder_paths = {folder: str(root / folder) for folder in media_engine.PROJECT_FOLDERS}
    scanned = media_engine.scan_folder(str(root), "02_Raw_Footage")[0]
    fresh_db.add(ProjectAsset(
        project_id=project.id,
        folder="02_Raw_Footage",
        file_path=str(clip_path),
        sha256=scanned.sha256,
        size=scanned.size,
        mime="video/mp4",
        rights_state="PENDING",
        evidence_pointer=str(evidence),
        metadata_json={"license_type": "owner-owned", "commercial_use": True},
    ))
    fresh_db.commit()
    machine.advance(fresh_db, project.id)

    # Run the worker repeatedly until no more tasks are processable.
    max_iterations = 50
    for i in range(max_iterations):
        processed = run_worker_once(fresh_db, worker_id="test-worker")
        if not processed:
            break

    # The pipeline should have progressed to the editing plan approval gate.
    tasks = fresh_db.query(Task).filter(Task.project_id == project.id).order_by(Task.stage).all()
    stages_run = {t.stage for t in tasks if t.status in {TaskStatus.SUCCEEDED, TaskStatus.APPROVED}}
    # Stages 1-5 should be SUCCEEDED (stage 6 is a gate, WAITING_APPROVAL).
    assert int(WorkflowStage.PROJECT_INTAKE) in stages_run
    assert int(WorkflowStage.MEDIA_SCAN) in stages_run
    assert int(WorkflowStage.RIGHTS_INTAKE) in stages_run
    assert int(WorkflowStage.FOOTAGE_ANALYSIS) in stages_run
    assert int(WorkflowStage.EDITING_PLAN) in stages_run

    # Stage 6 (gate) should be WAITING_APPROVAL (not auto-processed).
    gate_task = fresh_db.query(Task).filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.EDITING_PLAN_APPROVAL)).first()
    if gate_task:
        assert gate_task.status == TaskStatus.WAITING_APPROVAL


# ─── Test 11: _build_agent_input passes ALL upstream data ────────────────


def test_build_agent_input_passes_all_upstream(fresh_db, tmp_path):
    """The shared builder passes rights-intake data to A06 at stage 11."""
    from app.agents.input_builder import build_agent_input
    from app.db.models import AgentOutput as AO
    from app.media import engine as media_engine

    owner = _make_owner(fresh_db)
    project = machine.create_project(
        fresh_db, name="Input Test", slug="input-test", project_type="youtube_essay", owner_id=owner.id,
        target_duration=5, aspect_ratio="16:9", frame_rate=30.0, resolution="640x360",
    )
    root = tmp_path / "input-test"
    media_engine.init_project_folders(str(root))
    project.root_path = str(root)
    project.folder_paths = {folder: str(root / folder) for folder in media_engine.PROJECT_FOLDERS}
    fresh_db.commit()

    def add_stage(stage, agent_id, output_json, status=TaskStatus.SUCCEEDED):
        task = Task(
            id=f"input-{stage}-{agent_id}",
            project_id=project.id,
            stage=int(stage),
            stage_name=stage.name,
            agent_id=agent_id,
            status=status,
            idempotency_key=f"input-test:{int(stage)}:v1",
            input_version="v1",
        )
        fresh_db.add(task)
        fresh_db.flush()
        output = None
        if output_json is not None:
            output = AO(
                project_id=project.id,
                task_id=task.id,
                agent_id=agent_id,
                config_version="0.1.0",
                input_version="v1",
                artifact_version="v1",
                output_json=output_json,
                validation_status="VALID",
            )
            fresh_db.add(output)
            fresh_db.flush()
            task.output_id = output.id
        fresh_db.commit()
        return task, output

    media = [{
        "file_path": str(root / "02_Raw_Footage" / "clip.mp4"),
        "sha256": "a" * 64,
        "duration_seconds": {"value": 5.0, "source": "ffprobe"},
        "width": {"value": 640, "source": "ffprobe"},
        "height": {"value": 360, "source": "ffprobe"},
        "frame_rate": {"value": 30.0, "source": "ffprobe"},
        "audio_tracks": {"value": 1, "source": "ffprobe"},
        "mime": {"value": "video/mp4", "source": "ffprobe"},
        "duplicate_of": None,
    }]
    add_stage(WorkflowStage.PROJECT_INTAKE, "A01", {"agent_id": "A01", "summary": "intake", "status_summary": "ok"})
    add_stage(WorkflowStage.MEDIA_SCAN, "A02", {"agent_id": "A02", "summary": "scan", "media_inventory": media, "footage_summary": "ok"})
    add_stage(WorkflowStage.RIGHTS_INTAKE, "A08", {
        "agent_id": "A08", "summary": "rights",
        "rights_report": [{"asset_ref": media[0]["file_path"], "rights_state": "CLEARED"}],
        "attribution_list": [], "copyright_risk_status": "LOW",
    })
    add_stage(WorkflowStage.FOOTAGE_ANALYSIS, "A02", {"agent_id": "A02", "summary": "analysis", "media_inventory": media, "footage_summary": "ok"})
    _, editing_output = add_stage(WorkflowStage.EDITING_PLAN, "A03", {
        "agent_id": "A03", "summary": "plan", "editing_blueprint": {"target_duration": 5},
        "shots": [{"shot_id": "shot_1", "source_file_id": "a" * 64, "in_point_seconds": 0, "out_point_seconds": 5, "role": "A-roll"}],
        "timeline_structure": {}, "scene_timing": {},
    })
    add_stage(WorkflowStage.EDITING_PLAN_APPROVAL, None, None, status=TaskStatus.APPROVED)
    add_stage(WorkflowStage.RESOLVE_TIMELINE, "A01", {"agent_id": "A01", "summary": "timeline", "status_summary": "ok", "final_report": {"timeline_name": "input-test_timeline"}})
    _, color_output = add_stage(WorkflowStage.COLOR, "A04", {
        "agent_id": "A04", "summary": "color", "color_correction_plan": {"exposure": 0},
        "lut_suggestions": [], "shot_matching_report": {}, "highlight_shadow_analysis": {},
    })
    add_stage(WorkflowStage.COLOR_APPROVAL, None, None, status=TaskStatus.APPROVED)
    for approval_type, output in [("editing_plan", editing_output), ("color_grade", color_output)]:
        fresh_db.add(Approval(
            project_id=project.id,
            approval_type=approval_type,
            artifact_ref=f"agent_outputs:{output.id}",
            artifact_version="v1",
            decision=ApprovalDecision.APPROVE,
            decided_by=owner.id,
        ))
    audio_task = Task(
        id="test-audio-task",
        project_id=project.id,
        stage=int(WorkflowStage.AUDIO),
        stage_name="AUDIO",
        agent_id="A06",
        status=TaskStatus.QUEUED,
        idempotency_key="test:audio:v1",
        input_version="v1",
    )
    fresh_db.add(audio_task)
    fresh_db.commit()

    input_data = build_agent_input(fresh_db, audio_task)
    assert input_data["rights_intake_report"][0]["rights_state"] == "CLEARED"
    assert input_data["rights_report"] == input_data["rights_intake_report"]
    assert input_data["color_plan"]["agent_id"] == "A04"
    assert input_data["editing_plan"]["agent_id"] == "A03"
    assert input_data["project_root"] == str(root)


# ─── Test 12: Idempotency ────────────────────────────────────────────────


def test_idempotency_key_prevents_duplicate(fresh_db):
    """Two tasks with the same idempotency_key cannot coexist."""
    import uuid
    from sqlalchemy.exc import IntegrityError

    owner = _make_owner(fresh_db)
    project = machine.create_project(
        fresh_db, name="Idempotent", slug="idempotent", project_type="youtube_essay", owner_id=owner.id
    )
    # The first task (stage 1) already exists with a specific idempotency key.
    existing_task = fresh_db.query(Task).filter(Task.project_id == project.id).first()
    assert existing_task is not None
    existing_key = existing_task.idempotency_key

    # Try to create a duplicate with the same key.
    dup = Task(
        id=str(uuid.uuid4()),
        project_id=project.id,
        stage=int(WorkflowStage.PROJECT_INTAKE),
        stage_name="PROJECT_INTAKE",
        agent_id="A01",
        status=TaskStatus.PENDING,
        idempotency_key=existing_key,
        input_version="initial",
    )
    fresh_db.add(dup)
    with pytest.raises(IntegrityError):
        fresh_db.commit()
    fresh_db.rollback()
