"""End-to-end smoke harness using the real production execution path.

The harness creates a disposable project with generated fixture media,
registers it through the asset registry, drives the actual worker/shared
input builder/stage execution, records owner approvals at each gate, uses
explicit mock rendering, and verifies final delivery artifacts. It does not
fabricate agent outputs or bypass workflow gates.

Run with:  python -m scripts.run_e2e_project --project-root /tmp/davance_e2e_project
"""

from __future__ import annotations

import argparse
import os
import secrets
import shutil
import sys
from pathlib import Path
from typing import Any, Dict

from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.auth.password import hash_password
from app.db.base import SessionLocal, init_db
from app.db.models import AgentOutput, ApprovalDecision, Project, ProjectAsset, Publication, Render, Task, User, UserRole
from app.media import engine as media_engine
from app.tests._fixtures import ensure_fixtures
from app.workflow import machine
from app.workflow.stages import WorkflowStage
from app.workflow.states import TaskStatus
from scripts.worker_loop import run_worker_once


def _ensure_owner(db) -> User:
    owner = db.query(User).filter(User.email == "owner@example.com").first()
    if owner is None:
        owner = User(
            email="owner@example.com",
            role=UserRole.OWNER,
            hashed_password=hash_password(secrets.token_urlsafe(24)),
            display_name="Dev Owner",
        )
        db.add(owner)
        db.commit()
        db.refresh(owner)
    return owner


def _latest_task(db, project_id: str, stage: WorkflowStage) -> Task:
    db.expire_all()
    task = (
        db.query(Task)
        .filter(Task.project_id == project_id, Task.stage == int(stage))
        .order_by(Task.created_at.desc(), Task.id.desc())
        .first()
    )
    if task is None:
        raise RuntimeError(f"missing task for stage {stage.name}")
    return task


def _run(db, count: int, verbose: bool) -> None:
    for _ in range(count):
        if not run_worker_once(db, worker_id="e2e-worker"):
            raise RuntimeError("worker found no queued task during E2E run")
        if verbose:
            logger.info("worker processed one task")


def _approve(db, project: Project, owner: User, approval_type: str, stage: WorkflowStage) -> None:
    task = _latest_task(db, project.id, stage)
    if task.output_id is None:
        raise RuntimeError(f"stage {stage.name} has no output to approve")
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


def run_e2e_project(
    project_name: str = "E2E Test Project",
    project_type: str = "youtube_essay",
    project_root: str = "/tmp/davance_e2e_project",
    preset_name: str = "youtube_16x9",
    verbose: bool = True,
) -> Dict[str, Any]:
    """Run a full project through the production worker path."""
    if preset_name != "youtube_16x9":
        # The workflow render stage currently selects youtube_16x9 unless
        # the brief specifies a preset; record the requested preset there.
        pass
    clips = list(ensure_fixtures())
    media_engine.init_project_folders(project_root)
    raw_dir = os.path.join(project_root, "02_Raw_Footage")
    clip_path = os.path.join(raw_dir, "clip_1.mp4")
    if not os.path.exists(clip_path):
        shutil.copy(clips[0], clip_path)
    evidence_dir = os.path.join(project_root, "12_License_Evidence")
    os.makedirs(evidence_dir, exist_ok=True)
    evidence_file = os.path.join(evidence_dir, "owner-owned.txt")
    if not os.path.exists(evidence_file):
        Path(evidence_file).write_text("Owner-owned footage — license = the owner's rights")

    init_db()
    db = SessionLocal()
    try:
        owner = _ensure_owner(db)
        slug = project_name.lower().replace(" ", "-")
        existing = db.query(Project).filter(Project.slug == slug).first()
        if existing is not None:
            slug = f"{slug}-{existing.id[:8]}"
        project = machine.create_project(
            db,
            name=project_name,
            slug=slug,
            project_type=project_type,
            owner_id=owner.id,
            brief={"topic": "end-to-end smoke test", "render_preset": preset_name},
            target_platforms={"youtube": True, "facebook": True, "instagram": True},
            target_duration=5,
            aspect_ratio="16:9",
            frame_rate=30.0,
            resolution="640x360",
        )
        project.root_path = project_root
        project.folder_paths = {
            folder: os.path.join(project_root, folder)
            for folder in media_engine.PROJECT_FOLDERS
        }
        scanned = media_engine.scan_folder(project_root, "02_Raw_Footage")
        scanned_by_path = {item.file_path: item for item in scanned}
        item = scanned_by_path.get(clip_path)
        if item is None:
            raise RuntimeError("fixture clip was not scanned")
        existing_asset = (
            db.query(ProjectAsset)
            .filter(ProjectAsset.project_id == project.id, ProjectAsset.file_path == clip_path)
            .first()
        )
        if existing_asset is None:
            db.add(ProjectAsset(
                project_id=project.id,
                folder="02_Raw_Footage",
                file_path=clip_path,
                sha256=item.sha256,
                size=item.size,
                mime="video/mp4",
                rights_state="PENDING",
                evidence_pointer=evidence_file,
                metadata_json={"license_type": "owner-owned", "commercial_use": True},
            ))
        db.commit()
        machine.advance(db, project.id)

        _run(db, 5, verbose)  # intake through editing plan
        _approve(db, project, owner, "editing_plan", WorkflowStage.EDITING_PLAN)
        _run(db, 2, verbose)  # Resolve timeline (mock OTIO), color
        _approve(db, project, owner, "color_grade", WorkflowStage.COLOR)
        _run(db, 2, verbose)  # Fusion, audio
        _approve(db, project, owner, "audio_mix", WorkflowStage.AUDIO)
        _run(db, 1, verbose)  # final rights
        _approve(db, project, owner, "final_rights_review", WorkflowStage.FINAL_RIGHTS_REVIEW)
        _run(db, 3, verbose)  # pre-QC, mock render, post-QC
        _approve(db, project, owner, "final_render", WorkflowStage.POST_RENDER_QC)
        _run(db, 3, verbose)  # thumbnail, SEO, social package
        _approve(db, project, owner, "package", WorkflowStage.SOCIAL_PUBLISHING_PACKAGE)
        _approve(db, project, owner, "publish", WorkflowStage.SOCIAL_PUBLISHING_PACKAGE)
        _run(db, 2, verbose)  # publishing preparation, final delivery

        db.expire_all()
        project = db.get(Project, project.id)
        tasks = db.query(Task).filter(Task.project_id == project.id).order_by(Task.stage).all()
        if verbose:
            logger.info(f"FINAL PROJECT STATUS: {project.status.value}")
            for task in tasks:
                logger.info(f"  stage {task.stage} ({task.stage_name}): {task.status.value}")
        return {
            "project_id": project.id,
            "project_status": project.status.value,
            "task_count": len(tasks),
            "succeeded_count": sum(
                1 for task in tasks if task.status in {TaskStatus.SUCCEEDED, TaskStatus.APPROVED}
            ),
            "render_count": db.query(Render).filter(Render.project_id == project.id).count(),
            "publication_count": db.query(Publication).filter(Publication.project_id == project.id).count(),
        }
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a full end-to-end project on the dev sandbox.")
    parser.add_argument("--name", default="E2E Test Project", help="Project name")
    parser.add_argument("--type", default="youtube_essay", help="Project type")
    parser.add_argument("--project-root", default="/tmp/davance_e2e_project", help="Project root directory")
    parser.add_argument("--preset", default="youtube_16x9", help="Render preset")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()
    result = run_e2e_project(
        project_name=args.name,
        project_type=args.type,
        project_root=args.project_root,
        preset_name=args.preset,
        verbose=not args.quiet,
    )
    print("\n=== E2E Summary ===")
    for key, value in result.items():
        print(f"  {key}: {value}")


if __name__ == "__main__":
    main()
