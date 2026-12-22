"""Task 10 reliability tests: worker ownership, shared inputs, render lifecycle."""

from __future__ import annotations

import os
import shutil
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from app.agents.base import AgentRunResult
from app.agents.input_builder import AgentInputValidationError, build_agent_input
from app.config import get_settings
from app.db.base import SessionLocal
from app.db.models import (
    AgentOutput,
    Approval,
    ApprovalDecision,
    ProjectAsset,
    Render,
    RenderStatus,
    Task,
    User,
    UserRole,
)
from app.media import engine as media_engine
from app.render.dispatcher import RenderLifecycleError, cancel_render_lifecycle, dispatch_render
from app.render.mock_renderer import mock_render
from app.resolve.client import ResolveResult
from app.tests._fixtures import ensure_fixtures
from app.workflow import machine
from app.workflow.health import health_marker_is_fresh, write_health_marker
from app.workflow.reaper import reap_once
from app.workflow.stages import WorkflowStage
from app.workflow.states import TaskStatus

CLIP_A, _, _ = ensure_fixtures()


@contextmanager
def _settings(**values):
    old = {key: os.environ.get(key) for key in values}
    for key, value in values.items():
        os.environ[key] = str(value)
    get_settings.cache_clear()
    try:
        yield get_settings()
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        get_settings.cache_clear()


def _owner(db):
    owner = User(email="owner@example.com", role=UserRole.OWNER, hashed_password="x")
    db.add(owner)
    db.commit()
    db.refresh(owner)
    return owner


def _project(db, tmp_path, slug="task10"):
    owner = _owner(db)
    project = machine.create_project(
        db,
        name="Task 10 Project",
        slug=slug,
        project_type="youtube_essay",
        owner_id=owner.id,
        target_duration=5,
        aspect_ratio="16:9",
        frame_rate=30.0,
        resolution="640x360",
    )
    root = tmp_path / slug
    media_engine.init_project_folders(str(root))
    clip_path = root / "02_Raw_Footage" / "clip_a.mp4"
    shutil.copy(CLIP_A, clip_path)
    evidence = root / "12_License_Evidence" / "owner-owned.txt"
    evidence.write_text("Owner-owned footage")
    project.root_path = str(root)
    project.folder_paths = {folder: str(root / folder) for folder in media_engine.PROJECT_FOLDERS}
    scanned = media_engine.scan_folder(str(root), "02_Raw_Footage")[0]
    asset = ProjectAsset(
        project_id=project.id,
        folder="02_Raw_Footage",
        file_path=str(clip_path),
        sha256=scanned.sha256,
        size=scanned.size,
        mime="video/mp4",
        rights_state="CLEARED",
        evidence_pointer=str(evidence),
        metadata_json={"license_type": "owner-owned", "commercial_use": True},
    )
    db.add(asset)
    db.commit()
    db.refresh(project)
    return owner, project, root, asset


def _media(asset):
    return [{
        "file_path": asset.file_path,
        "sha256": asset.sha256,
        "duration_seconds": {"value": 5.0, "source": "ffprobe"},
        "width": {"value": 640, "source": "ffprobe"},
        "height": {"value": 360, "source": "ffprobe"},
        "frame_rate": {"value": 30.0, "source": "ffprobe"},
        "audio_tracks": {"value": 1, "source": "ffprobe"},
        "mime": {"value": "video/mp4", "source": "ffprobe"},
        "duplicate_of": None,
    }]


def _add_stage(db, project, stage, agent_id, output_json, status=TaskStatus.SUCCEEDED, version="v1"):
    task = Task(
        id=f"{project.slug}-{int(stage)}-{version}",
        project_id=project.id,
        stage=int(stage),
        stage_name=stage.name,
        agent_id=agent_id,
        status=status,
        idempotency_key=f"{project.id}:{int(stage)}:{version}:{agent_id}",
        input_version=version,
    )
    db.add(task)
    db.flush()
    output = None
    if output_json is not None:
        output = AgentOutput(
            project_id=project.id,
            task_id=task.id,
            agent_id=agent_id,
            config_version="0.1.0",
            input_version=version,
            artifact_version=version,
            output_json=output_json,
            validation_status="VALID",
        )
        db.add(output)
        db.flush()
        task.output_id = output.id
    db.commit()
    return task, output


def _approve(db, project, owner, approval_type, output):
    db.add(Approval(
        project_id=project.id,
        approval_type=approval_type,
        artifact_ref=f"agent_outputs:{output.id}",
        artifact_version=output.artifact_version or output.input_version or "v1",
        decision=ApprovalDecision.APPROVE,
        decided_by=owner.id,
    ))
    db.commit()


def _full_upstream(db, tmp_path, slug="task10-full"):
    owner, project, root, asset = _project(db, tmp_path, slug=slug)
    media = _media(asset)
    rights = [{
        "asset_ref": asset.file_path,
        "rights_state": "CLEARED",
        "license_type": "owner-owned",
        "evidence_pointer": asset.evidence_pointer,
        "attribution_required": False,
    }]
    outputs = {}
    # Remove the initial intake task created by create_project; the helper
    # creates a complete, deterministic upstream graph.
    db.query(Task).filter(Task.project_id == project.id).delete()
    db.commit()
    specs = [
        (WorkflowStage.PROJECT_INTAKE, "A01", {"agent_id": "A01", "summary": "intake", "status_summary": "ok"}),
        (WorkflowStage.MEDIA_SCAN, "A02", {"agent_id": "A02", "summary": "scan", "media_inventory": media, "footage_summary": "ok"}),
        (WorkflowStage.RIGHTS_INTAKE, "A08", {"agent_id": "A08", "summary": "rights", "rights_report": rights, "attribution_list": [], "copyright_risk_status": "LOW"}),
        (WorkflowStage.FOOTAGE_ANALYSIS, "A02", {"agent_id": "A02", "summary": "analysis", "media_inventory": media, "footage_summary": "ok"}),
        (WorkflowStage.EDITING_PLAN, "A03", {
            "agent_id": "A03", "summary": "plan", "editing_blueprint": {"target_duration": 5},
            "shots": [{"shot_id": "shot_1", "source_file_id": asset.sha256, "in_point_seconds": 0, "out_point_seconds": 5, "role": "A-roll"}],
            "timeline_structure": {}, "scene_timing": {},
        }),
        (WorkflowStage.RESOLVE_TIMELINE, "A01", {"agent_id": "A01", "summary": "timeline", "status_summary": "ok", "final_report": {"timeline_name": f"{slug}_timeline", "otio_path": str(root / "07_Resolve_Project" / "timeline.otio")}}),
        (WorkflowStage.COLOR, "A04", {"agent_id": "A04", "summary": "color", "color_correction_plan": {"exposure": 0}, "lut_suggestions": [], "shot_matching_report": {}, "highlight_shadow_analysis": {}}),
        (WorkflowStage.FUSION, "A05", {"agent_id": "A05", "summary": "fusion", "fusion_workflow": {"title": "Title01"}, "motion_graphics_plan": {}, "title_design": {}, "template_recommendations": []}),
        (WorkflowStage.AUDIO, "A06", {"agent_id": "A06", "summary": "audio", "audio_editing_plan": {}, "sound_design_blueprint": {}, "music_placement": [], "sfx_list": [], "audio_qc": {"status": "PASS"}}),
        (WorkflowStage.FINAL_RIGHTS_REVIEW, "A08", {"agent_id": "A08", "summary": "final rights", "rights_report": rights, "attribution_list": [], "copyright_risk_status": "LOW"}),
        (WorkflowStage.PRE_RENDER_QC, "A07", {"agent_id": "A07", "summary": "qc", "qc_report": [{"name": "rights", "tool": "existence", "measured": True, "threshold": True, "passed": True}], "qc_status": "PASS", "technical_errors": [], "delivery_readiness": "READY"}),
        (WorkflowStage.RENDER, "A01", {"agent_id": "A01", "summary": "render", "status_summary": "ok", "final_report": {"render_status": "COMPLETED"}}),
        (WorkflowStage.POST_RENDER_QC, "A07", {"agent_id": "A07", "summary": "post qc", "qc_report": [{"name": "file_exists", "tool": "existence", "measured": True, "threshold": True, "passed": True}], "qc_status": "PASS", "technical_errors": [], "delivery_readiness": "READY"}),
        (WorkflowStage.THUMBNAIL, "A09", {"agent_id": "A09", "summary": "thumbs", "thumbnails": [
            {"variation_id": f"v{i}", "file_path": str(root / "10_Thumbnails" / f"v{i}.jpg"), "concept": "c", "text_options": ["x"], "palette": ["#000"], "aspect_ratio": "16:9"}
            for i in range(1, 4)
        ], "review_report": {}}),
        (WorkflowStage.SEO, "A10", {"agent_id": "A10", "summary": "seo", "titles": ["Title"], "description": "Description", "keywords": [], "tags": ["tag"], "hashtags": ["#tag"], "chapters": [], "metadata_package": {}}),
        (WorkflowStage.SOCIAL_PUBLISHING_PACKAGE, "A11", {
            "agent_id": "A11", "summary": "packages",
            "platform_packages": [{"platform": "youtube", "title": "Title", "description": "Description", "tags": [], "hashtags": [], "video_file_ref": "render.mp4"}],
            "manual_delivery_path": str(root / "11_SEO_Package" / "manual.zip"),
            "publishing_checklist": {},
        }),
        (WorkflowStage.PUBLISHING_OR_MANUAL, "A11", {
            "agent_id": "A11", "summary": "publishing",
            "platform_packages": [{"platform": "youtube", "title": "Title", "description": "Description", "tags": [], "hashtags": [], "video_file_ref": "render.mp4"}],
            "manual_delivery_path": str(root / "11_SEO_Package" / "manual.zip"),
            "publishing_checklist": {},
        }),
    ]
    for stage, agent_id, output_json in specs:
        status = TaskStatus.APPROVED if stage == WorkflowStage.FINAL_RIGHTS_REVIEW else TaskStatus.SUCCEEDED
        _, output = _add_stage(db, project, stage, agent_id, output_json, status=status)
        outputs[stage] = output
    for gate in [
        WorkflowStage.EDITING_PLAN_APPROVAL,
        WorkflowStage.COLOR_APPROVAL,
        WorkflowStage.AUDIO_APPROVAL,
        WorkflowStage.FINAL_RENDER_APPROVAL,
        WorkflowStage.PACKAGE_APPROVAL,
        WorkflowStage.PUBLISH_APPROVAL,
    ]:
        _add_stage(db, project, gate, None, None, status=TaskStatus.APPROVED)
    _approve(db, project, owner, "editing_plan", outputs[WorkflowStage.EDITING_PLAN])
    _approve(db, project, owner, "color_grade", outputs[WorkflowStage.COLOR])
    _approve(db, project, owner, "audio_mix", outputs[WorkflowStage.AUDIO])
    _approve(db, project, owner, "final_rights_review", outputs[WorkflowStage.FINAL_RIGHTS_REVIEW])
    _approve(db, project, owner, "final_render", outputs[WorkflowStage.POST_RENDER_QC])
    _approve(db, project, owner, "package", outputs[WorkflowStage.SOCIAL_PUBLISHING_PACKAGE])
    _approve(db, project, owner, "publish", outputs[WorkflowStage.SOCIAL_PUBLISHING_PACKAGE])
    render = Render(
        project_id=project.id,
        preset="youtube_16x9",
        file_path=str(root / "09_Exports" / slug / f"{slug}_v01_youtube_16x9.mp4"),
        filename=f"{slug}_v01_youtube_16x9.mp4",
        sha256="b" * 64,
        size=12345,
        duration_seconds=5.0,
        codec="h264",
        width=1920,
        height=1080,
        fps=30.0,
        version=1,
        status=RenderStatus.COMPLETED,
        progress_percent=100.0,
        completed_at=datetime.now(timezone.utc),
        idempotency_key=f"render:{project.id}:fixture",
    )
    db.add(render)
    db.commit()
    db.refresh(render)
    return owner, project, root, asset, outputs, render


def _transient_task(project, stage, agent_id):
    return Task(
        id=f"transient-{int(stage)}-{agent_id}",
        project_id=project.id,
        stage=int(stage),
        stage_name=stage.name,
        agent_id=agent_id,
        status=TaskStatus.QUEUED,
        idempotency_key=f"transient:{project.id}:{int(stage)}:{agent_id}",
        input_version="v1",
    )


def test_health_marker_rejects_stale_corrupt_and_stopped(tmp_path):
    marker = tmp_path / "worker_alive"
    write_health_marker(marker, service="worker", worker_id="w1", state="idle")
    assert health_marker_is_fresh(marker, stale_seconds=45, service="worker")
    write_health_marker(
        marker, service="worker", worker_id="w1", state="idle", timestamp=time.time() - 100
    )
    assert not health_marker_is_fresh(marker, stale_seconds=45, service="worker")
    marker.write_text("not json")
    assert not health_marker_is_fresh(marker, stale_seconds=45, service="worker")
    write_health_marker(marker, service="worker", worker_id="w1", state="stopped")
    assert not health_marker_is_fresh(marker, stale_seconds=45, service="worker")


def test_long_running_task_heartbeats_and_is_not_reaped(db, monkeypatch):
    from scripts.worker_loop import run_worker_once
    import app.workflow.execution as execution

    owner = _owner(db)
    project = machine.create_project(
        db, name="Long Task", slug="long-task", project_type="youtube_essay", owner_id=owner.id
    )
    machine.advance(db, project.id)

    class SlowAgent:
        def run(self, input_data):
            time.sleep(0.45)
            return AgentRunResult(
                ok=True,
                output_json={
                    "agent_id": "A01", "schema_version": "0.1.0", "summary": "done",
                    "warnings": [], "project_brief": {}, "status_summary": "ok",
                    "approval_request": None, "final_report": None,
                },
            )

    monkeypatch.setattr(execution, "get_agent", lambda agent_id: SlowAgent())
    with _settings(
        WORKER_HEARTBEAT_INTERVAL_SECONDS="0.05",
        WORKER_HEARTBEAT_TIMEOUT_SECONDS="0.2",
        WORKER_HEALTH_STALE_SECONDS="0.1",
    ):
        worker = threading.Thread(
            target=lambda: run_worker_once(db, worker_id="slow-worker"), daemon=True
        )
        worker.start()
        time.sleep(0.3)  # longer than zombie timeout; heartbeats keep it alive
        assert reap_once() == 0
        worker.join(timeout=5)
    assert not worker.is_alive()
    db.expire_all()
    task = db.query(Task).filter(Task.project_id == project.id, Task.stage == 1).first()
    assert task.status == TaskStatus.SUCCEEDED


def test_reclaimed_task_cannot_be_completed_by_former_worker(db):
    owner = _owner(db)
    project = machine.create_project(
        db, name="Ownership", slug="ownership", project_type="youtube_essay", owner_id=owner.id
    )
    machine.advance(db, project.id)
    task = db.query(Task).filter(Task.project_id == project.id, Task.stage == 1).first()
    first = machine.start_task(db, task.id, worker_id="worker-a")
    first_token = first.claim_token
    first.heartbeat_at = datetime.now(timezone.utc) - timedelta(seconds=120)
    db.commit()
    assert reap_once(db) == 1
    second = machine.start_task(db, task.id, worker_id="worker-b")
    assert second is not None and second.claim_token != first_token
    assert not machine.heartbeat(db, task.id, claim_token=first_token, worker_id="worker-a")
    output = {
        "agent_id": "A01", "summary": "done", "status_summary": "ok",
        "project_brief": {}, "approval_request": None, "final_report": None,
    }
    with pytest.raises(machine.OwnershipLostError):
        machine.complete_task(
            db, task.id, output_json=output, agent_id="A01", config_version="0.1.0",
            input_version="v1", claim_token=first_token,
        )
    db.rollback()
    with pytest.raises(machine.OwnershipLostError):
        machine.fail_task(
            db, task.id, error_type="agent_error", message="stale", agent_id="A01",
            claim_token=first_token,
        )
    db.rollback()
    completed = machine.complete_task(
        db, task.id, output_json=output, agent_id="A01", config_version="0.1.0",
        input_version="v1", claim_token=second.claim_token,
    )
    assert completed.status == TaskStatus.SUCCEEDED
    assert db.query(AgentOutput).filter(AgentOutput.task_id == task.id).count() == 1


def test_concurrent_claim_has_exactly_one_winner(db):
    owner = _owner(db)
    project = machine.create_project(
        db, name="Concurrent Claim", slug="concurrent-claim", project_type="youtube_essay", owner_id=owner.id
    )
    machine.advance(db, project.id)
    task = db.query(Task).filter(Task.project_id == project.id, Task.stage == 1).first()
    barrier = threading.Barrier(2)
    results = []

    def claim(worker_id):
        session = SessionLocal()
        try:
            barrier.wait(timeout=5)
            claimed = machine.start_task(session, task.id, worker_id=worker_id)
            results.append(claimed.id if claimed else None)
        except Exception as exc:  # SQLite may serialize with a lock error.
            session.rollback()
            results.append(f"error:{type(exc).__name__}")
        finally:
            session.close()

    threads = [threading.Thread(target=claim, args=(f"worker-{i}",)) for i in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert results.count(task.id) == 1


def test_reaper_recovery_limit(db):
    owner = _owner(db)
    project = machine.create_project(
        db, name="Recovery Limit", slug="recovery-limit", project_type="youtube_essay", owner_id=owner.id
    )
    machine.advance(db, project.id)
    task = db.query(Task).filter(Task.project_id == project.id, Task.stage == 1).first()
    with _settings(TASK_MAX_RECOVERIES="1"):
        claimed = machine.start_task(db, task.id, worker_id="worker-a")
        claimed.heartbeat_at = datetime.now(timezone.utc) - timedelta(seconds=120)
        db.commit()
        assert reap_once(db) == 1
        db.expire_all()
        assert db.get(Task, task.id).status == TaskStatus.QUEUED
        claimed = machine.start_task(db, task.id, worker_id="worker-b")
        claimed.heartbeat_at = datetime.now(timezone.utc) - timedelta(seconds=120)
        db.commit()
        assert reap_once(db) == 1
    db.expire_all()
    recovered = db.get(Task, task.id)
    assert recovered.status in {TaskStatus.FAILED, TaskStatus.NEEDS_REVIEW}
    assert recovered.recovery_count == 2


def test_shared_input_builder_covers_a01_through_a11(db, tmp_path):
    _, project, root, _, _, render = _full_upstream(db, tmp_path)
    cases = [
        (WorkflowStage.PROJECT_INTAKE, "A01", ["brief"]),
        (WorkflowStage.MEDIA_SCAN, "A02", ["files", "asset_inventory"]),
        (WorkflowStage.RIGHTS_INTAKE, "A08", ["assets", "project_root"]),
        (WorkflowStage.FOOTAGE_ANALYSIS, "A02", ["media_scan", "files"]),
        (WorkflowStage.EDITING_PLAN, "A03", ["media_inventory", "rights_intake_report"]),
        (WorkflowStage.RESOLVE_TIMELINE, "A01", ["editing_plan", "media_inventory"]),
        (WorkflowStage.COLOR, "A04", ["editing_plan", "media_inventory"]),
        (WorkflowStage.FUSION, "A05", ["editing_plan", "color_plan"]),
        (WorkflowStage.AUDIO, "A06", ["media_inventory", "rights_intake_report", "color_plan"]),
        (WorkflowStage.FINAL_RIGHTS_REVIEW, "A08", ["assets", "fusion_plan", "audio_plan"]),
        (WorkflowStage.PRE_RENDER_QC, "A07", ["color_plan", "fusion_plan", "audio_plan", "final_rights_report"]),
        (WorkflowStage.RENDER, "A01", ["editing_plan", "color_plan", "fusion_plan", "audio_plan", "pre_render_qc", "exports_root"]),
        (WorkflowStage.POST_RENDER_QC, "A07", ["render_file_path", "render_metadata", "preset_name"]),
        (WorkflowStage.THUMBNAIL, "A09", ["editing_plan", "qc_report", "render_metadata", "thumbnails_root"]),
        (WorkflowStage.SEO, "A10", ["editing_plan", "qc_report", "render_metadata"]),
        (WorkflowStage.SOCIAL_PUBLISHING_PACKAGE, "A11", ["seo_package", "thumbnails", "rights_report", "render_metadata", "seo_package_root"]),
        (WorkflowStage.PUBLISHING_OR_MANUAL, "A11", ["platform_packages", "seo_package", "thumbnails", "render_metadata"]),
        (WorkflowStage.FINAL_DELIVERY, "A01", ["platform_packages", "rights_report", "qc_report", "render_metadata", "project_root"]),
    ]
    seen_agents = set()
    for stage, agent_id, required_keys in cases:
        data = build_agent_input(db, _transient_task(project, stage, agent_id))
        seen_agents.add(agent_id)
        for key in required_keys:
            assert data.get(key) not in (None, "", [], {}), f"{stage.name} missing {key}"
        assert data["brief"]["slug"] == project.slug
        assert stage == WorkflowStage.PROJECT_INTAKE or data["artifact_sources"]
    assert seen_agents == {f"A{i:02d}" for i in range(1, 12)}
    post_qc = build_agent_input(db, _transient_task(project, WorkflowStage.POST_RENDER_QC, "A07"))
    assert post_qc["render_metadata"]["render_id"] == render.id
    assert post_qc["render_metadata"]["sha256"] == "b" * 64


def test_shared_input_builder_rejects_stale_or_unapproved_artifacts(db, tmp_path):
    _, project, _, _, outputs, _ = _full_upstream(db, tmp_path, slug="task10-stale")
    # A newer correction task makes the previously approved editing plan stale.
    _add_stage(
        db, project, WorkflowStage.EDITING_PLAN, "A03", None,
        status=TaskStatus.NEEDS_REVIEW, version="v2",
    )
    with pytest.raises(AgentInputValidationError):
        build_agent_input(db, _transient_task(project, WorkflowStage.RESOLVE_TIMELINE, "A01"))


def test_http_claim_uses_same_shared_input_builder(db):
    from app.routers.workers import claim_task

    owner = _owner(db)
    project = machine.create_project(
        db, name="HTTP Claim", slug="http-claim", project_type="youtube_essay", owner_id=owner.id
    )
    machine.advance(db, project.id)
    claimed = claim_task(agent_id="A01", auth="http-worker", db=db)
    assert claimed is not None
    task = db.get(Task, claimed.task_id)
    assert claimed.claim_token == task.claim_token
    assert claimed.input_data == build_agent_input(db, task)


class FakeResolveClient:
    def __init__(self, *, statuses=None, status_timeouts=0):
        self.commands = []
        self.statuses = list(statuses or ["rendering", "completed"])
        self.status_timeouts = status_timeouts
        self.results = {}

    def enqueue(self, command, project_id=None, critical=False, **kwargs):
        command_id = f"cmd-{len(self.commands) + 1}-{command.command}"
        self.commands.append((command.command, dict(command.payload), kwargs))
        self.results[command_id] = command
        return command_id

    def wait_result(self, command_id, timeout_seconds, poll_interval_seconds=1.0, description=""):
        command = self.results[command_id]
        if command.command == "render_add_job":
            return ResolveResult(command_id=command_id, ok=True, value={"job_id": "job-123"})
        if command.command == "render_start":
            assert command.payload["job_id"] == "job-123"
            return ResolveResult(command_id=command_id, ok=True, value={"started": True, "job_id": "job-123"})
        if command.command == "render_cancel":
            return ResolveResult(command_id=command_id, ok=True, value={"cancelled": True})
        if command.command == "render_status":
            if self.status_timeouts:
                self.status_timeouts -= 1
                raise TimeoutError("controller disconnected")
            status = self.statuses.pop(0) if self.statuses else "completed"
            if status == "completed":
                output_path = command.payload.get("output_path")
                # The render payload is on add-job; recover it from commands.
                add_payload = next(payload for name, payload, _ in self.commands if name == "render_add_job")
                output_path = add_payload["output_path"]
                if not os.path.exists(output_path):
                    mock_render(
                        source_clip_path=CLIP_A,
                        output_dir=os.path.dirname(output_path),
                        filename=os.path.basename(output_path),
                        preset_name="youtube_16x9",
                    )
                return ResolveResult(
                    command_id=command_id, ok=True,
                    value={"status": "completed", "progress_percent": 100},
                )
            return ResolveResult(
                command_id=command_id, ok=True,
                value={"status": status, "progress_percent": 50 if status == "rendering" else 0},
            )
        return ResolveResult(command_id=command_id, ok=True, value={})


@pytest.fixture
def no_conform(monkeypatch):
    """These tests cover the render protocol; the conform step has its own tests (test_resolve_conform.py)."""
    from app.resolve import conform

    monkeypatch.setattr(conform, "build_conform_plan", lambda *args, **kwargs: conform.ConformPlan())


def _render_ready_task(db, tmp_path, slug):
    _, project, root, asset, outputs, fixture_render = _full_upstream(db, tmp_path, slug=slug)
    # Remove fixture completed render so dispatch allocates v1 in exports.
    db.delete(fixture_render)
    db.commit()
    task = db.query(Task).filter(
        Task.project_id == project.id, Task.stage == int(WorkflowStage.RENDER)
    ).first()
    task.status = TaskStatus.RUNNING
    task.claimed_by = "render-worker"
    task.claim_token = "render-claim"
    task.heartbeat_at = datetime.now(timezone.utc)
    db.commit()
    return project, root, task


def test_production_render_waits_for_ack_status_and_verifies_file(db, tmp_path, monkeypatch, no_conform):
    project, root, task = _render_ready_task(db, tmp_path, "task10-render")
    fake = FakeResolveClient(statuses=["rendering", "completed"])
    with _settings(
        RENDER_MODE="resolve",
        RENDER_STATUS_POLL_INTERVAL_SECONDS="0.01",
        RENDER_COMMAND_ACK_TIMEOUT_SECONDS="1",
        RENDER_TIMEOUT_SECONDS="10",
    ):
        render = dispatch_render(
            db, task, project, preset_name="youtube_16x9",
            exports_root=str(root / "09_Exports"), client=fake,
            idempotency_key="render-test-1",
        )
        duplicate = dispatch_render(
            db, task, project, preset_name="youtube_16x9",
            exports_root=str(root / "09_Exports"), client=fake,
            idempotency_key="render-test-1",
        )
    assert render.status == RenderStatus.COMPLETED
    assert duplicate.id == render.id
    assert render.resolve_job_id == "job-123"
    assert render.sha256 and len(render.sha256) == 64
    assert render.size and render.size > 0
    assert render.width == 1920 and render.height == 1080
    assert [name for name, _, _ in fake.commands] == [
        "render_add_job", "render_start", "render_status", "render_status"
    ]


def test_production_render_recovers_from_status_disconnect(db, tmp_path, no_conform):
    project, root, task = _render_ready_task(db, tmp_path, "task10-disconnect")
    fake = FakeResolveClient(statuses=["completed"], status_timeouts=1)
    with _settings(
        RENDER_MODE="resolve",
        RENDER_STATUS_POLL_INTERVAL_SECONDS="0.01",
        RENDER_COMMAND_ACK_TIMEOUT_SECONDS="0.1",
        RENDER_TIMEOUT_SECONDS="10",
    ):
        render = dispatch_render(
            db, task, project, exports_root=str(root / "09_Exports"), client=fake,
            idempotency_key="render-disconnect-1",
        )
    assert render.status == RenderStatus.COMPLETED
    assert [name for name, _, _ in fake.commands].count("render_add_job") == 1


def test_production_render_timeout_never_completes(db, tmp_path, no_conform):
    project, root, task = _render_ready_task(db, tmp_path, "task10-timeout")
    fake = FakeResolveClient(statuses=["rendering"] * 20)
    with _settings(
        RENDER_MODE="resolve",
        RENDER_STATUS_POLL_INTERVAL_SECONDS="0.01",
        RENDER_COMMAND_ACK_TIMEOUT_SECONDS="0.1",
        RENDER_TIMEOUT_SECONDS="0.05",
    ):
        with pytest.raises(RenderLifecycleError):
            dispatch_render(
                db, task, project, exports_root=str(root / "09_Exports"), client=fake,
                idempotency_key="render-timeout-1",
            )
    render = db.query(Render).filter(Render.idempotency_key == "render-timeout-1").first()
    assert render.status == RenderStatus.TIMED_OUT
    assert not render.sha256


def test_render_cancel_requires_acknowledgement(db, tmp_path):
    project, root, task = _render_ready_task(db, tmp_path, "task10-cancel")
    render = Render(
        project_id=project.id,
        task_id=task.id,
        preset="youtube_16x9",
        file_path=str(root / "09_Exports" / "cancel.mp4"),
        filename="cancel.mp4",
        version=1,
        status=RenderStatus.RENDERING,
        resolve_job_id="job-123",
        idempotency_key="render-cancel-1",
    )
    db.add(render)
    db.commit()
    fake = FakeResolveClient()
    updated = cancel_render_lifecycle(db, render, client=fake)
    assert updated.status == RenderStatus.CANCELLED
    assert fake.commands[0][0] == "render_cancel"
