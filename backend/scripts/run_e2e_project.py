"""End-to-end test harness — runs a full project through the workflow engine.

This harness exercises the COMPLETE pipeline on the dev sandbox:
  1. Create a project (stage 1).
  2. Run media intake (scans 02_Raw_Footage → project_assets).
  3. Advance through stages 2–5 (Media Scan → Rights Intake → Footage
     Analysis → Editing Plan) using the REAL A02/A03/A08 agents.
  4. Owner APPROVE the Editing Plan (stage 6 gate).
  5. Advance through stages 7–11 (Resolve Timeline is a no-op on dev;
     Color, Fusion, Audio run the real A04/A05/A06; Final Rights Review
     runs A08).
  6. Pre-render QC (stage 12, real A07).
  7. Render (stage 13, mock renderer produces a real .mp4).
  8. Post-render QC (stage 14, real A07 post-render).
  9. Owner APPROVE Final Render (stage 15 gate).
 10. Thumbnail + SEO (stage 16, real A09 + A10 in parallel).
 11. Social Publishing Package (stage 17, real A11).
 12. Owner APPROVE Package (stage 18 gate).
 13. Owner APPROVE Publish (stage 19 gate).
 14. Mark manual delivery (stage 20).
 15. Final Delivery (stage 21).

Run with:  python -m scripts.run_e2e_project --project-root /tmp/davance_e2e_project

The harness prints a per-stage summary + the final project status. It's
used by the Phase 7 tests AND by the owner for a manual smoke test.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict

from loguru import logger

# Make the backend package importable.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings
from app.db.base import SessionLocal, init_db
from app.db.models import AgentOutput, Project, Publication, Render, Task, User, UserRole
from app.workflow import machine
from app.workflow.states import ProjectStatus, TaskStatus
from app.workflow.stages import WorkflowStage
from app.auth.password import hash_password
from app.agents.synthetic import get_agent
from app.media import engine as media_engine
from app.render.presets import get_preset, make_filename
from app.render.dispatcher import dispatch_render
from app.render.post_render_qc import post_render_qc
from app.render.delivery_report import generate_delivery_report
from app.tests._fixtures import ensure_fixtures


def _setup_project_root(project_root: str, clips: list[str]) -> None:
    """Create the 14-folder structure + copy the sample clips in."""
    media_engine.init_project_folders(project_root)
    raw = os.path.join(project_root, "02_Raw_Footage")
    for i, clip in enumerate(clips):
        dst = os.path.join(raw, f"clip_{i+1}.mp4")
        if not os.path.exists(dst):
            shutil.copy(clip, dst)


def _ensure_owner(db) -> User:
    """Get or create a dev owner user."""
    owner = db.query(User).filter(User.email == "owner@example.com").first()
    if owner is None:
        owner = User(email="owner@example.com", role=UserRole.OWNER, hashed_password=hash_password("changeme"), display_name="Dev Owner")
        db.add(owner)
        db.commit()
        db.refresh(owner)
    return owner


def _run_agent_for_task(db, task: Task, project_root: str) -> bool:
    """Run the agent for a task and commit its output. Returns True on success."""
    agent = get_agent(task.agent_id) if task.agent_id else None
    if agent is None:
        # Gate stage — no agent to run.
        return True
    # Build the input data from the project state.
    input_data: Dict[str, Any] = {"project_id": task.project_id, "stage": task.stage, "project_root": project_root}
    project = db.get(Project, task.project_id)
    if project:
        input_data["brief"] = {
            "name": project.name, "type": project.type, "slug": project.slug,
            "target_duration": project.target_duration, "aspect_ratio": project.aspect_ratio,
            "frame_rate": project.frame_rate, "resolution": project.resolution,
            **(project.brief or {}),
        }
    # Pull upstream outputs.
    upstream = db.query(AgentOutput).filter(AgentOutput.project_id == task.project_id).order_by(AgentOutput.created_at.desc()).all()
    seen = set()
    for out in upstream:
        if out.task_id is None:
            continue
        t = db.get(Task, out.task_id)
        if t is None or t.stage in seen:
            continue
        seen.add(t.stage)
        stage_name = WorkflowStage(t.stage).name.lower()
        if stage_name == "footage_analysis":
            input_data["media_inventory"] = out.output_json.get("media_inventory", [])
        elif stage_name == "editing_plan":
            input_data["editing_plan"] = out.output_json
        elif stage_name == "rights_intake":
            input_data["rights_report"] = out.output_json.get("rights_report", [])
    # For A02, also pass the scanned files from project_assets.
    from app.db.models import ProjectAsset
    if task.agent_id == "A02":
        assets = db.query(ProjectAsset).filter(ProjectAsset.project_id == task.project_id).all()
        input_data["files"] = [
            {"file_path": a.file_path, "sha256": a.sha256 or ""}
            for a in assets if a.folder in {"02_Raw_Footage", "03_Audio", "04_Images", "05_Stock_Media"}
        ]
    if task.agent_id == "A08":
        assets = db.query(ProjectAsset).filter(ProjectAsset.project_id == task.project_id).all()
        input_data["assets"] = [
            {
                "asset_ref": a.file_path,
                "license_type": (a.metadata_json or {}).get("license_type"),
                "evidence_pointer": a.evidence_pointer,
                "commercial_use": (a.metadata_json or {}).get("commercial_use", True),
            }
            for a in assets
        ]
    # Run the agent.
    result = agent.run(input_data)
    if not result.ok:
        machine.fail_task(db, task.id, error_type="agent_error", message=result.error or "agent failed", agent_id=task.agent_id or "system")
        return False
    machine.complete_task(
        db, task.id, output_json=result.output_json, agent_id=task.agent_id,
        config_version="0.1.0", input_version=task.input_version or "v1",
    )
    return True


def _approve_gate(db, project: Project, approval_type: str, artifact_ref: str, artifact_version: str, decided_by: int) -> None:
    """Record an owner APPROVE on a gate."""
    from app.db.models import ApprovalDecision
    machine.record_approval(
        db, project_id=project.id, approval_type=approval_type,
        artifact_ref=artifact_ref, artifact_version=artifact_version,
        decision=ApprovalDecision.APPROVE, decided_by=decided_by,
    )


def run_e2e_project(
    project_name: str = "E2E Test Project",
    project_type: str = "youtube_essay",
    project_root: str = "/tmp/davance_e2e_project",
    preset_name: str = "youtube_16x9",
    verbose: bool = True,
) -> Dict[str, Any]:
    """Run a full project end-to-end. Returns a summary dict.

    This is the smoke test the owner runs to verify the whole pipeline.
    """
    clips = list(ensure_fixtures())
    _setup_project_root(project_root, clips)

    # Fresh DB.
    init_db()
    db = SessionLocal()
    try:
        owner = _ensure_owner(db)

        # ─── Stage 1: Project Intake ────────────────────────────────────────
        project = machine.create_project(
            db, name=project_name, slug=project_name.lower().replace(" ", "-"),
            project_type=project_type, owner_id=owner.id,
            brief={"target_platforms": ["youtube"]},
            target_duration=30, aspect_ratio="16:9", frame_rate=30.0, resolution="640x360",
        )
        if verbose:
            logger.info(f"Stage 1 (Project Intake): project {project.id} created")
        # Run stage 1's agent (A01) to complete it and create downstream tasks.
        machine.advance(db, project.id)
        s1 = db.query(Task).filter(Task.project_id == project.id, Task.stage == 1).first()
        if s1 and s1.status == TaskStatus.QUEUED:
            machine.start_task(db, s1.id, worker_id="e2e")
            _run_agent_for_task(db, s1, project_root)
            if verbose:
                t = db.get(Task, s1.id)
                logger.info(f"Stage 1 (Project Intake): {t.status.value}")

        # ─── Media Intake (scan 02_Raw_Footage) ────────────────────────────
        from app.db.models import ProjectAsset
        for folder in ["02_Raw_Footage"]:
            files = media_engine.scan_folder(project_root, folder)
            for f in files:
                db.add(ProjectAsset(
                    project_id=project.id, folder=folder, file_path=f.file_path,
                    sha256=f.sha256, size=f.size, mime=f.extension,
                    rights_state="PENDING", metadata_json={"license_type": "owner-owned", "commercial_use": True},
                ))
        # Set evidence_pointer for the owner-owned license so A08 clears them.
        evidence_dir = os.path.join(project_root, "12_License_Evidence")
        os.makedirs(evidence_dir, exist_ok=True)
        evidence_file = os.path.join(evidence_dir, "owner-owned.txt")
        if not os.path.exists(evidence_file):
            with open(evidence_file, "w") as f:
                f.write("Owner-owned footage — license = the owner's rights")
        for a in db.query(ProjectAsset).filter(ProjectAsset.project_id == project.id).all():
            a.evidence_pointer = evidence_file
            meta = dict(a.metadata_json or {})
            meta["license_type"] = "owner-owned"
            meta["commercial_use"] = True
            a.metadata_json = meta
        db.commit()
        if verbose:
            logger.info(f"Media Intake: scanned 02_Raw_Footage")

        # ─── Advance through stages 2–5 (real agents) ────────────────────
        for stage_num in [2, 3, 4, 5]:
            machine.advance(db, project.id)
            task = db.query(Task).filter(Task.project_id == project.id, Task.stage == stage_num).first()
            if task is None:
                continue
            # Claim + run the agent.
            machine.start_task(db, task.id, worker_id="e2e")
            ok = _run_agent_for_task(db, task, project_root)
            if verbose:
                t = db.query(Task).get(task.id) if False else db.get(Task, task.id)
                logger.info(f"Stage {stage_num} ({t.stage_name}): {'OK' if ok else 'FAILED'} ({t.status.value})")

        # ─── Stage 6: Editing Plan Approval gate ──────────────────────────
        machine.advance(db, project.id)
        s5 = db.query(Task).filter(Task.project_id == project.id, Task.stage == 5).first()
        _approve_gate(db, project, "editing_plan", f"agent_outputs:{s5.output_id}", s5.input_version or "v1", owner.id)
        if verbose:
            logger.info("Stage 6 (Editing Plan Approval): APPROVED")

        # ─── Stages 7–13: Resolve Timeline, Color (+approval), Fusion, Audio (+approval), Rights ─
        # Gap A: COLOR_APPROVAL (stage 9) + AUDIO_APPROVAL (stage 12) are owner gates
        # inserted after COLOR (8) and AUDIO (11). The agent stages run; the gates
        # are approved inline.
        # Stages with agents: 7 (RESOLVE_TIMELINE), 8 (COLOR), 10 (FUSION), 11 (AUDIO), 13 (FINAL_RIGHTS_REVIEW).
        # Stages that are gates: 9 (COLOR_APPROVAL), 12 (AUDIO_APPROVAL).
        for stage in [WorkflowStage.RESOLVE_TIMELINE, WorkflowStage.COLOR]:
            machine.advance(db, project.id)
            tasks = db.query(Task).filter(Task.project_id == project.id, Task.stage == int(stage)).all()
            for t in tasks:
                if t.status == TaskStatus.QUEUED:
                    machine.start_task(db, t.id, worker_id="e2e")
                    _run_agent_for_task(db, t, project_root)
            if verbose:
                logger.info(f"Stage {int(stage)} ({stage.name}): complete")

        # ─── Stage 9: Color Approval gate (Gap A) ──────────────────────────
        machine.advance(db, project.id)
        s8 = db.query(Task).filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.COLOR)).first()
        if s8 and s8.output_id:
            _approve_gate(db, project, "color_grade", f"agent_outputs:{s8.output_id}", s8.input_version or "v1", owner.id)
            if verbose:
                logger.info("Stage 9 (Color Approval): APPROVED")

        # ─── Stages 10 (Fusion) + 11 (Audio) ──────────────────────────────
        for stage in [WorkflowStage.FUSION, WorkflowStage.AUDIO]:
            machine.advance(db, project.id)
            tasks = db.query(Task).filter(Task.project_id == project.id, Task.stage == int(stage)).all()
            for t in tasks:
                if t.status == TaskStatus.QUEUED:
                    machine.start_task(db, t.id, worker_id="e2e")
                    _run_agent_for_task(db, t, project_root)
            if verbose:
                logger.info(f"Stage {int(stage)} ({stage.name}): complete")

        # ─── Stage 12: Audio Approval gate (Gap A) ─────────────────────────
        machine.advance(db, project.id)
        s11 = db.query(Task).filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.AUDIO)).first()
        if s11 and s11.output_id:
            _approve_gate(db, project, "audio_mix", f"agent_outputs:{s11.output_id}", s11.input_version or "v1", owner.id)
            if verbose:
                logger.info("Stage 12 (Audio Approval): APPROVED")

        # ─── Stage 13: Final Rights Review (self-gate) ─────────────────────
        # The A08 agent runs first, then the owner approves.
        machine.advance(db, project.id)
        s13_tasks = db.query(Task).filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.FINAL_RIGHTS_REVIEW)).all()
        for t in s13_tasks:
            if t.status == TaskStatus.QUEUED:
                machine.start_task(db, t.id, worker_id="e2e")
                _run_agent_for_task(db, t, project_root)
        if verbose:
            logger.info(f"Stage 13 (Final Rights Review): agent complete")
        # Approve the self-gate.
        s13 = db.query(Task).filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.FINAL_RIGHTS_REVIEW)).first()
        if s13:
            db.expire_all()
            s13 = db.get(Task, s13.id)
            if s13.status == TaskStatus.SUCCEEDED and s13.output_id:
                _approve_gate(db, project, "final_rights_review", f"agent_outputs:{s13.output_id}", s13.input_version or "v1", owner.id)
                if verbose:
                    logger.info("Stage 13 (Final Rights Review): APPROVED")

        # ─── Stage 14: Pre-render QC ─────────────────────────────────────
        machine.advance(db, project.id)
        s14 = db.query(Task).filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.PRE_RENDER_QC)).first()
        if s14:
            machine.start_task(db, s14.id, worker_id="e2e")
            _run_agent_for_task(db, s14, project_root)
            if verbose:
                t = db.get(Task, s14.id)
                logger.info(f"Stage 14 (Pre-render QC): {t.status.value}")

        # ─── Stage 15: Render (mock renderer) ────────────────────────────
        machine.advance(db, project.id)
        s15 = db.query(Task).filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.RENDER)).first()
        render = None
        if s15:
            machine.start_task(db, s15.id, worker_id="e2e")
            from app.db.models import ProjectAsset
            asset = db.query(ProjectAsset).filter(ProjectAsset.project_id == project.id, ProjectAsset.folder == "02_Raw_Footage").first()
            source_clip = asset.file_path if asset else clips[0]
            exports_root = os.path.join(project_root, "09_Exports")
            render = dispatch_render(
                db=db, task=s15, project=project, preset_name=preset_name,
                source_clip_path=source_clip, exports_root=exports_root,
            )
            machine.complete_task(
                db, s15.id, output_json={"render_id": render.id, "file_path": render.file_path},
                agent_id="A01", config_version="0.1.0", input_version=s15.input_version or "v1",
            )
            if verbose:
                logger.info(f"Stage 15 (Render): {render.filename}")

        # ─── Stage 16: Post-render QC ────────────────────────────────────
        machine.advance(db, project.id)
        s16 = db.query(Task).filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.POST_RENDER_QC)).first()
        render = db.query(Render).filter(Render.project_id == project.id).order_by(Render.created_at.desc()).first()
        if s16 and render:
            machine.start_task(db, s16.id, worker_id="e2e")
            from app.agents.a07_post_render import A07PostRenderReal
            agent = A07PostRenderReal()
            result = agent.run({
                "render_file_path": render.file_path, "preset_name": render.preset,
                "expected_duration": project.target_duration, "loudness_target_preset": render.preset,
            })
            if result.ok:
                machine.complete_task(
                    db, s16.id, output_json=result.output_json, agent_id="A07",
                    config_version="0.1.0", input_version=s16.input_version or "v1",
                )
                from app.db.models import QCStatus
                try:
                    render.qc_status = QCStatus(result.output_json["qc_status"])
                except (ValueError, KeyError):
                    pass
                db.commit()
            if verbose:
                t = db.get(Task, s16.id)
                logger.info(f"Stage 16 (Post-render QC): {t.status.value}")

        # ─── Stage 17: Final Render Approval gate ────────────────────────
        machine.advance(db, project.id)
        if render:
            _approve_gate(db, project, "final_render", f"renders:{render.id}", f"v{render.version:02d}", owner.id)
            if verbose:
                logger.info("Stage 17 (Final Render Approval): APPROVED")

        # ─── Stages 18 + 19: Thumbnail (A09) + SEO (A10) in parallel (Gap B) ─
        machine.advance(db, project.id)
        for stage in [WorkflowStage.THUMBNAIL, WorkflowStage.SEO]:
            tasks = db.query(Task).filter(Task.project_id == project.id, Task.stage == int(stage)).all()
            for t in tasks:
                if t.status == TaskStatus.QUEUED:
                    machine.start_task(db, t.id, worker_id="e2e")
                    input_data = {"project_root": project_root}
                    if t.agent_id == "A09":
                        input_data["thumbnails_root"] = os.path.join(project_root, "10_Thumbnails")
                        # A09 needs the brief + editing_plan.
                        input_data["brief"] = {"name": project.name, "slug": project.slug, "aspect_ratio": project.aspect_ratio or "16:9", "type": project.type}
                        a03 = db.query(AgentOutput).filter(AgentOutput.project_id == project.id, AgentOutput.agent_id == "A03").order_by(AgentOutput.created_at.desc()).first()
                        input_data["editing_plan"] = a03.output_json if a03 else {}
                    elif t.agent_id == "A10":
                        # A10 needs the brief + editing_plan.
                        input_data["brief"] = {"name": project.name, "type": project.type}
                        a03 = db.query(AgentOutput).filter(AgentOutput.project_id == project.id, AgentOutput.agent_id == "A03").order_by(AgentOutput.created_at.desc()).first()
                        input_data["editing_plan"] = a03.output_json if a03 else {}
                    agent = get_agent(t.agent_id)
                    result = agent.run(input_data)
                    if result.ok:
                        machine.complete_task(
                            db, t.id, output_json=result.output_json, agent_id=t.agent_id,
                            config_version="0.1.0", input_version=t.input_version or "v1",
                        )
            if verbose:
                logger.info(f"Stage {int(stage)} ({stage.name}): complete")

        # ─── Stage 20: Social Publishing Package (A11) ───────────────────
        machine.advance(db, project.id)
        s20 = db.query(Task).filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.SOCIAL_PUBLISHING_PACKAGE)).first()
        if s20:
            machine.start_task(db, s20.id, worker_id="e2e")
            a09 = db.query(AgentOutput).filter(AgentOutput.project_id == project.id, AgentOutput.agent_id == "A09").order_by(AgentOutput.created_at.desc()).first()
            a10 = db.query(AgentOutput).filter(AgentOutput.project_id == project.id, AgentOutput.agent_id == "A10").order_by(AgentOutput.created_at.desc()).first()
            input_data = {
                "brief": {"name": project.name, "slug": project.slug},
                "seo_package": a10.output_json if a10 else {},
                "thumbnails": a09.output_json.get("thumbnails", []) if a09 else [],
                "render_file_path": render.file_path if render else "",
                "seo_package_root": os.path.join(project_root, "11_SEO_Package"),
            }
            agent = get_agent("A11")
            result = agent.run(input_data)
            if result.ok:
                machine.complete_task(
                    db, s20.id, output_json=result.output_json, agent_id="A11",
                    config_version="0.1.0", input_version=s20.input_version or "v1",
                )
            if verbose:
                logger.info(f"Stage 20 (Social Publishing Package): complete")

        # ─── Stage 21: Package Approval gate ──────────────────────────────
        machine.advance(db, project.id)
        _approve_gate(db, project, "package", f"agent_outputs:{s20.output_id if s20 else 0}", "v1", owner.id)
        if verbose:
            logger.info("Stage 21 (Package Approval): APPROVED")

        # ─── Stage 22: Publish Approval gate ──────────────────────────────
        machine.advance(db, project.id)
        _approve_gate(db, project, "publish", f"agent_outputs:{s20.output_id if s20 else 0}", "v1", owner.id)
        if verbose:
            logger.info("Stage 22 (Publish Approval): APPROVED")

        # ─── Stage 23: Manual Delivery ───────────────────────────────────
        machine.advance(db, project.id)
        s23 = db.query(Task).filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.PUBLISHING_OR_MANUAL)).first()
        if s23:
            machine.start_task(db, s23.id, worker_id="e2e")
            a11 = db.query(AgentOutput).filter(AgentOutput.project_id == project.id, AgentOutput.agent_id == "A11").order_by(AgentOutput.created_at.desc()).first()
            manual_path = (a11.output_json or {}).get("manual_delivery_path") if a11 else None
            if manual_path:
                db.add(Publication(
                    project_id=project.id, platform="manual", package_path=manual_path,
                    publish_status="manual",
                ))
                db.commit()
            machine.complete_task(
                db, s23.id, output_json={"platform": "manual", "publish_status": "manual"},
                agent_id="A11", config_version="0.1.0", input_version=s23.input_version or "v1",
            )
            if verbose:
                logger.info("Stage 23 (Manual Delivery): complete")

        # ─── Stage 24: Final Delivery ─────────────────────────────────────
        machine.advance(db, project.id)
        s24 = db.query(Task).filter(Task.project_id == project.id, Task.stage == int(WorkflowStage.FINAL_DELIVERY)).first()
        if s24:
            machine.start_task(db, s24.id, worker_id="e2e")
            report_path = os.path.join(project_root, "13_Reports", f"delivery_{project.slug}.pdf")
            renders = db.query(Render).filter(Render.project_id == project.id).all()
            try:
                generate_delivery_report(
                    project=project, renders=renders,
                    qc_reports={r.id: {"qc_report": [], "qc_status": r.qc_status.value if r.qc_status else "—", "delivery_readiness": "—"} for r in renders},
                    rights_report=[], approvals=[], editing_plan=None, output_path=report_path,
                )
            except Exception as exc:
                logger.warning(f"delivery report generation failed: {exc!r}")
            machine.complete_task(
                db, s24.id, output_json={"delivery_report": report_path},
                agent_id="A01", config_version="0.1.0", input_version=s24.input_version or "v1",
            )
            if verbose:
                logger.info(f"Stage 24 (Final Delivery): complete (report={report_path})")

        machine.advance(db, project.id)
        db.refresh(project)
        if verbose:
            logger.info(f"FINAL PROJECT STATUS: {project.status.value}")
            tasks = db.query(Task).filter(Task.project_id == project.id).order_by(Task.stage).all()
            for t in tasks:
                logger.info(f"  stage {t.stage} ({t.stage_name}): {t.status.value}")

        return {
            "project_id": project.id,
            "project_status": project.status.value,
            "task_count": db.query(Task).filter(Task.project_id == project.id).count(),
            "succeeded_count": db.query(Task).filter(Task.project_id == project.id, Task.status == TaskStatus.SUCCEEDED).count(),
            "render_count": db.query(Render).filter(Render.project_id == project.id).count(),
            "publication_count": db.query(Publication).filter(Publication.project_id == project.id).count(),
        }
    finally:
        db.close()


def main():
    parser = argparse.ArgumentParser(description="Run a full end-to-end project on the dev sandbox.")
    parser.add_argument("--name", default="E2E Test Project", help="Project name")
    parser.add_argument("--type", default="youtube_essay", help="Project type")
    parser.add_argument("--project-root", default="/tmp/davance_e2e_project", help="Project root directory")
    parser.add_argument("--preset", default="youtube_16x9", help="Render preset")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()
    result = run_e2e_project(
        project_name=args.name, project_type=args.type,
        project_root=args.project_root, preset_name=args.preset,
        verbose=not args.quiet,
    )
    print("\n=== E2E Summary ===")
    for k, v in result.items():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
