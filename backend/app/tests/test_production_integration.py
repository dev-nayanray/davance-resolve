"""Production-path integration tests using real services and transactions.

Scenario A/B/C drives a generated-media project through the actual worker,
shared input builder, approval gates, explicit mock render, post-render QC,
thumbnail/SEO/package generation, publishing preparation, and final delivery.
Scenario D exercises failure/recovery paths without fabricating successful
agent outputs.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import zipfile
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError

from app.config import get_settings
from app.db.base import SessionLocal, engine
from app.db.models import (
    AgentOutput,
    ApprovalDecision,
    Project,
    ProjectAsset,
    Publication,
    Render,
    RenderStatus,
    Task,
    User,
    UserRole,
)
from app.media import engine as media_engine
from app.tests._fixtures import ensure_fixtures
from app.workflow import machine
from app.workflow.reaper import reap_once
from app.workflow.stages import PHOTO_STAGES, WorkflowStage, pipeline_stages
from app.workflow.states import ProjectStatus, TaskStatus
from scripts.worker_loop import run_worker_once

pytestmark = pytest.mark.integration
CLIP_A, _, _ = ensure_fixtures()


def _owner(db):
    owner = User(email="owner@example.com", role=UserRole.OWNER, hashed_password="x")
    db.add(owner)
    db.commit()
    db.refresh(owner)
    return owner


def _setup_project(
    db,
    tmp_path,
    *,
    slug="production-integration",
    license_type="owner-owned",
    corrupt=False,
):
    owner = _owner(db)
    project = machine.create_project(
        db,
        name="Production Integration",
        slug=slug,
        project_type="youtube_essay",
        owner_id=owner.id,
        brief={"topic": "reliable video workflow"},
        target_platforms={"youtube": True, "facebook": True, "instagram": True},
        target_duration=5,
        aspect_ratio="16:9",
        frame_rate=30.0,
        resolution="640x360",
    )
    root = tmp_path / slug
    media_engine.init_project_folders(str(root))
    clip_path = root / "02_Raw_Footage" / "clip_a.mp4"
    if corrupt:
        clip_path.write_bytes(b"not a video")
        sha256 = hashlib.sha256(clip_path.read_bytes()).hexdigest()
        size = clip_path.stat().st_size
    else:
        shutil.copy(CLIP_A, clip_path)
        scanned = media_engine.scan_folder(str(root), "02_Raw_Footage")[0]
        sha256 = scanned.sha256
        size = scanned.size
    evidence = root / "12_License_Evidence" / "license.txt"
    evidence.write_text(f"License evidence: {license_type}")
    project.root_path = str(root)
    project.folder_paths = {folder: str(root / folder) for folder in media_engine.PROJECT_FOLDERS}
    asset = ProjectAsset(
        project_id=project.id,
        folder="02_Raw_Footage",
        file_path=str(clip_path),
        sha256=sha256,
        size=size,
        mime="video/mp4",
        rights_state="PENDING",
        evidence_pointer=str(evidence),
        metadata_json={"license_type": license_type, "commercial_use": True},
    )
    db.add(asset)
    db.commit()
    db.refresh(project)
    machine.advance(db, project.id)
    return owner, project, root, asset


def _latest_task(db, project_id: str, stage: WorkflowStage) -> Task:
    db.expire_all()
    task = (
        db.query(Task)
        .filter(Task.project_id == project_id, Task.stage == int(stage))
        .order_by(Task.created_at.desc(), Task.id.desc())
        .first()
    )
    assert task is not None, f"missing task for {stage.name}"
    return task


def _run_worker(db, count: int = 1) -> None:
    for _ in range(count):
        assert run_worker_once(db, worker_id="integration-worker") is True


def _approve(db, project, owner, approval_type: str, stage: WorkflowStage) -> None:
    task = _latest_task(db, project.id, stage)
    assert task.output_id is not None, f"{stage.name} has no output to approve"
    output = db.get(AgentOutput, task.output_id)
    machine.record_approval(
        db,
        project_id=project.id,
        approval_type=approval_type,
        artifact_ref=f"agent_outputs:{output.id}",
        artifact_version=output.artifact_version or output.input_version or "v1",
        decision=ApprovalDecision.APPROVE,
        decided_by=owner.id,
    )
    machine.advance(db, project.id)


def _output(db, project_id: str, stage: WorkflowStage) -> dict:
    task = _latest_task(db, project_id, stage)
    assert task.output_id is not None
    return db.get(AgentOutput, task.output_id).output_json


def test_scenarios_a_b_c_full_production_path(db, tmp_path):
    owner, project, root, asset = _setup_project(db, tmp_path)
    original_hash = hashlib.sha256(open(asset.file_path, "rb").read()).hexdigest()

    # Scenario A: intake, media, rights, analysis, editing plan, approval.
    _run_worker(db, 5)  # stages 1, 2, 3, 4, 5
    for stage in [
        WorkflowStage.PROJECT_INTAKE,
        WorkflowStage.MEDIA_SCAN,
        WorkflowStage.RIGHTS_INTAKE,
        WorkflowStage.FOOTAGE_ANALYSIS,
        WorkflowStage.EDITING_PLAN,
    ]:
        assert _latest_task(db, project.id, stage).status == TaskStatus.SUCCEEDED
    assert _latest_task(db, project.id, WorkflowStage.EDITING_PLAN_APPROVAL).status == TaskStatus.WAITING_APPROVAL
    _approve(db, project, owner, "editing_plan", WorkflowStage.EDITING_PLAN)
    assert _latest_task(db, project.id, WorkflowStage.RESOLVE_TIMELINE).status == TaskStatus.QUEUED

    # Scenario B: timeline, color/Fusion/audio, rights, and gates.
    _run_worker(db, 2)  # Resolve timeline (mock OTIO), color
    assert (root / "07_Resolve_Project" / f"{project.slug}_main_v1.otio").is_file()  # versioned main timeline (Phase 7)
    _approve(db, project, owner, "color_grade", WorkflowStage.COLOR)
    _run_worker(db, 2)  # Fusion and audio
    _approve(db, project, owner, "audio_mix", WorkflowStage.AUDIO)
    _run_worker(db, 1)  # final rights review
    assert _latest_task(db, project.id, WorkflowStage.FINAL_RIGHTS_REVIEW).status == TaskStatus.SUCCEEDED
    _approve(db, project, owner, "final_rights_review", WorkflowStage.FINAL_RIGHTS_REVIEW)
    assert _latest_task(db, project.id, WorkflowStage.FINAL_RIGHTS_REVIEW).status == TaskStatus.APPROVED

    # Scenario C: pre-QC, explicit mock render, post-QC, package, delivery.
    _run_worker(db, 3)  # pre-render QC, render, post-render QC
    from app.render.dispatcher import main_renders, render_kind

    # Phase 7: the render step also renders Agent 4's highlight and short; delivery uses the main render.
    render = main_renders(db.query(Render).filter(Render.project_id == project.id)).one()
    cuts = {render_kind(r): r for r in db.query(Render).filter(Render.project_id == project.id)}
    assert set(cuts) <= {"main", "highlight", "short"}
    for kind, cut in cuts.items():
        assert cut.status == RenderStatus.COMPLETED, (kind, cut.error)
    if "short" in cuts:
        assert (cuts["short"].width, cuts["short"].height) == (1080, 1920)
    assert render.status == RenderStatus.COMPLETED
    assert render.sha256 and len(render.sha256) == 64
    assert render.size and render.size > 0
    assert render.width == 1920 and render.height == 1080
    assert _output(db, project.id, WorkflowStage.POST_RENDER_QC)["qc_status"] in {
        "PASS", "PASS_WITH_WARNINGS"
    }
    _approve(db, project, owner, "final_render", WorkflowStage.POST_RENDER_QC)
    _run_worker(db, 3)  # thumbnail, SEO, social package
    thumbnails = _output(db, project.id, WorkflowStage.THUMBNAIL)["thumbnails"]
    assert len(thumbnails) == 3
    assert all(os.path.isfile(item["file_path"]) and os.path.getsize(item["file_path"]) > 0 for item in thumbnails)
    seo = _output(db, project.id, WorkflowStage.SEO)
    assert seo["titles"] and seo["description"] and seo["tags"]
    package = _output(db, project.id, WorkflowStage.SOCIAL_PUBLISHING_PACKAGE)
    assert len(package["platform_packages"]) == 3
    assert os.path.isfile(package["manual_delivery_path"])
    _approve(db, project, owner, "package", WorkflowStage.SOCIAL_PUBLISHING_PACKAGE)
    _approve(db, project, owner, "publish", WorkflowStage.SOCIAL_PUBLISHING_PACKAGE)
    _run_worker(db, 2)  # publishing preparation, final delivery

    db.expire_all()
    project = db.get(Project, project.id)
    assert project.status == ProjectStatus.COMPLETED
    latest_by_stage = {}
    for task in db.query(Task).filter(Task.project_id == project.id).order_by(Task.created_at, Task.id):
        latest_by_stage[task.stage] = task
    # Every step of the video pipeline ran, and none of the photo pipeline's (Phase 10).
    assert set(latest_by_stage) == {int(stage) for stage in pipeline_stages(project.type)}
    assert not set(latest_by_stage) & {int(stage) for stage in PHOTO_STAGES}
    assert all(
        task.status in {TaskStatus.SUCCEEDED, TaskStatus.APPROVED}
        for task in latest_by_stage.values()
    )
    publications = db.query(Publication).filter(Publication.project_id == project.id).all()
    assert {pub.platform for pub in publications} == {"youtube", "facebook", "instagram"}
    assert all(pub.publish_status.value == "approved" for pub in publications)
    final_report = _output(db, project.id, WorkflowStage.FINAL_DELIVERY)["final_report"]
    assert os.path.isfile(final_report["delivery_report_path"])
    assert os.path.getsize(final_report["delivery_report_path"]) > 0
    assert os.path.isfile(final_report["delivery_zip_path"])
    with zipfile.ZipFile(final_report["delivery_zip_path"]) as archive:
        names = set(archive.namelist())
    assert "delivery_manifest.json" in names
    assert any(name.endswith(".pdf") for name in names)
    assert any(name.endswith("_manual_delivery.zip") for name in names)
    # Original media was never modified.
    assert hashlib.sha256(open(asset.file_path, "rb").read()).hexdigest() == original_hash


def test_scenario_d_worker_crash_recovery_without_duplicate_output(db, tmp_path):
    _, project, _, _ = _setup_project(db, tmp_path, slug="crash-recovery")
    task = _latest_task(db, project.id, WorkflowStage.PROJECT_INTAKE)
    claimed = machine.start_task(db, task.id, worker_id="crashed-worker")
    claimed.heartbeat_at = datetime.now(timezone.utc) - timedelta(seconds=120)
    db.commit()
    assert reap_once(db) == 1
    _run_worker(db, 1)
    assert _latest_task(db, project.id, WorkflowStage.PROJECT_INTAKE).status == TaskStatus.SUCCEEDED
    assert db.query(AgentOutput).filter(AgentOutput.task_id == task.id).count() == 1


def test_scenario_d_redis_disconnection_does_not_block_database_workflow(db, tmp_path, monkeypatch):
    _, project, _, _ = _setup_project(db, tmp_path, slug="redis-disconnect")
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:6390/0")
    get_settings.cache_clear()
    try:
        # Workflow execution is database-driven; Redis is infrastructure
        # only in the current architecture and is not on the execution path.
        _run_worker(db, 1)
    finally:
        get_settings.cache_clear()
    assert _latest_task(db, project.id, WorkflowStage.PROJECT_INTAKE).status == TaskStatus.SUCCEEDED


def test_scenario_d_database_disconnection_and_reconnection(db, tmp_path):
    _, project, _, _ = _setup_project(db, tmp_path, slug="db-reconnect")
    bad_engine = create_engine("sqlite:////nonexistent-directory/davance.db")
    with pytest.raises(OperationalError):
        with bad_engine.connect() as connection:
            connection.exec_driver_sql("SELECT 1")
    bad_engine.dispose()
    engine.dispose()
    session = SessionLocal()
    try:
        assert session.get(Project, project.id) is not None
        assert run_worker_once(session, worker_id="reconnected-worker") is True
        task = (
            session.query(Task)
            .filter(Task.project_id == project.id, Task.stage == 1)
            .first()
        )
        assert task.status == TaskStatus.SUCCEEDED
        assert session.query(AgentOutput).filter(AgentOutput.task_id == task.id).count() == 1
    finally:
        session.close()


def test_scenario_d_invalid_media_blocks_downstream(db, tmp_path):
    _, project, _, _ = _setup_project(db, tmp_path, slug="invalid-media", corrupt=True)
    _run_worker(db, 3)  # intake, media scan, rights intake (order may vary by claim)
    media_task = _latest_task(db, project.id, WorkflowStage.MEDIA_SCAN)
    assert media_task.status in {TaskStatus.BLOCKED, TaskStatus.NEEDS_REVIEW, TaskStatus.FAILED}
    editing = (
        db.query(Task)
        .filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.EDITING_PLAN))
        .first()
    )
    assert editing is None or editing.status not in {TaskStatus.QUEUED, TaskStatus.RUNNING, TaskStatus.SUCCEEDED}


def test_scenario_d_blocked_rights_blocks_downstream(db, tmp_path):
    _, project, _, _ = _setup_project(
        db, tmp_path, slug="blocked-rights", license_type="CC-BY-NC-4.0"
    )
    _run_worker(db, 3)  # intake, media scan, rights intake
    rights_task = _latest_task(db, project.id, WorkflowStage.RIGHTS_INTAKE)
    assert rights_task.status == TaskStatus.BLOCKED
    editing = (
        db.query(Task)
        .filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.EDITING_PLAN))
        .first()
    )
    assert editing is None or editing.status not in {TaskStatus.QUEUED, TaskStatus.RUNNING, TaskStatus.SUCCEEDED}
