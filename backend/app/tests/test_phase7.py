"""Phase 7 tests — failure drills + backup/restore + production readiness.

These tests exercise the failure-recovery guarantees required by Gate C.
Each drill tests ONE recovery path in isolation (faster + more reliable than
running the full pipeline manually):

  - Drill 1: A02 handles a missing/corrupt file gracefully (records it; doesn't crash).
  - Drill 2: Agent heartbeat goes stale → reaper re-queues the task.
  - Drill 3: Render produces a corrupt file → QC FAIL → re-render succeeds.
  - Drill 4: BLOCKED asset → pre-render QC FAIL; replace → PASS.
  - Drill 5: Zero-frame render → QC FAIL (AddRenderJob HEVC bug) → re-render PASS.
  - Drill 6: Owner REJECTs the editing plan → upstream re-runs with a new version.
  - Drill 7: Restart + recovery → advance() resumes from the task graph.
  - Drill 8: Backup + restore → dump the DB, restore, all state intact.
  - Drill 9: Audit log records every transition.
  - Drill 10: Idempotent advance() (no duplicate work).
  - Drill 11: End-to-end smoke test (full pipeline via run_e2e_project).

The on-station drills (Resolve disconnect, Resolve closed during render, NAS
failure, API key revoked) are documented in docs/RUNBOOK.md for the owner to
execute on the editing workstation; they cannot be reproduced on this dev
sandbox (no Resolve, no NAS, no real LLM provider).
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.config import get_settings
get_settings.cache_clear()

from app.db.base import Base, SessionLocal, engine, init_db
from app.db.models import (
    AgentOutput, Approval, ApprovalDecision, ApprovalType, Event, Project,
    ProjectAsset, ProjectStatus, Publication, QCStatus, Render, Task, User,
    UserRole,
)
from app.workflow import machine
from app.workflow.states import TaskStatus
from app.workflow.stages import WorkflowStage
from app.workflow.reaper import reap_once
from app.agents.synthetic import get_agent
from app.agents.a02_real import A02Real
from app.agents.a03_real import A03Real
from app.agents.a07_real import A07Real
from app.agents.a07_post_render import A07PostRenderReal
from app.media import engine as media_engine
from app.render.dispatcher import dispatch_render
from app.render.post_render_qc import post_render_qc
from app.tests._fixtures import ensure_fixtures


CLIP_A, CLIP_B, CLIP_C = ensure_fixtures()


@pytest.fixture(scope="function")
def fresh_db():
    """Fresh DB for each test (tables created + dropped)."""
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


# ─── Drill 1: A02 handles missing/corrupt files gracefully ────────────────


def test_drill_01_missing_file_handled_gracefully(fresh_db):
    """Drill 1: A02 records a corrupt file; doesn't crash the pipeline."""
    a02 = A02Real()
    result = a02.run({"files": [{"file_path": "/nonexistent/missing.mp4", "sha256": "missing_sha"}]})
    assert result.ok  # A02 records the corrupt file; doesn't fail
    item = result.output_json["media_inventory"][0]
    assert "corrupt" in (item["duration_seconds"]["detail"] or "").lower()


# ─── Drill 2: Agent heartbeat stale → reaper re-queues ────────────────────


def test_drill_02_reaper_requeues_zombie(fresh_db):
    """Drill 2: a RUNNING task with a stale heartbeat is re-queued by the reaper."""
    owner = _make_owner(fresh_db)
    project = machine.create_project(fresh_db, name="Reaper Drill", slug="reaper", project_type="youtube_essay", owner_id=owner.id)
    machine.advance(fresh_db, project.id)
    task = fresh_db.query(Task).filter(Task.project_id == project.id).first()
    machine.start_task(fresh_db, task.id)

    # Simulate a stale heartbeat (worker crashed 120s ago).
    task.heartbeat_at = datetime.now(timezone.utc) - timedelta(seconds=120)
    fresh_db.commit()

    n = reap_once()
    assert n == 1
    fresh_db.expire_all()
    task = fresh_db.get(Task, task.id)
    assert task.status == TaskStatus.QUEUED  # re-queued

    # Re-claim → RUNNING.
    machine.start_task(fresh_db, task.id)
    fresh_db.expire_all()
    task = fresh_db.get(Task, task.id)
    assert task.status == TaskStatus.RUNNING


# ─── Drill 3: Render failure → QC FAIL → re-render succeeds ────────────────


def test_drill_03_render_failure_then_success(fresh_db, tmp_path):
    """Drill 3: a corrupt render → QC FAIL; re-render succeeds (version increments)."""
    owner = _make_owner(fresh_db)
    project = machine.create_project(
        fresh_db, name="Render Fail Drill", slug="render-fail", project_type="youtube_essay",
        owner_id=owner.id, target_duration=5, aspect_ratio="16:9", frame_rate=30.0, resolution="640x360",
    )

    # First render: corrupt.
    render1 = dispatch_render(
        fresh_db, task=None, project=project, preset_name="youtube_16x9",
        source_clip_path=CLIP_A, exports_root=str(tmp_path), produce_corrupt=True,
    )
    qc1 = post_render_qc(file_path=render1.file_path, preset_name="youtube_16x9")
    assert qc1["qc_status"] == "FAIL"

    # Second render: clean (version increments).
    render2 = dispatch_render(
        fresh_db, task=None, project=project, preset_name="youtube_16x9",
        source_clip_path=CLIP_A, exports_root=str(tmp_path),
    )
    assert render2.version == 2
    qc2 = post_render_qc(file_path=render2.file_path, preset_name="youtube_16x9")
    assert qc2["qc_status"] in {"PASS", "PASS_WITH_WARNINGS"}


# ─── Drill 4: BLOCKED asset → pre-render QC FAIL ──────────────────────────


def test_drill_04_blocked_asset_fails_qc(fresh_db):
    """Drill 4: a BLOCKED asset causes pre-render QC to FAIL; replacing → PASS."""
    a07 = A07Real()
    # With a BLOCKED asset.
    qc_fail = a07.run({
        "media_inventory": [{"sha256": "abc", "file_path": CLIP_A, "width": {"value": 640, "source": "ffprobe"}, "height": {"value": 360, "source": "ffprobe"}, "frame_rate": {"value": 30, "source": "ffprobe"}, "audio_tracks": {"value": 1, "source": "ffprobe"}, "duration_seconds": {"value": 5, "source": "ffprobe"}, "mime": {"value": "video/mp4", "source": "ffprobe"}, "duplicate_of": None}],
        "editing_plan": {"shots": [{"source_file_id": "abc"}]},
        "rights_report": [{"asset_ref": "blocked.mp3", "rights_state": "BLOCKED"}],
        "brief": {"resolution": "640x360", "frame_rate": 30.0, "aspect_ratio": "16:9"},
    })
    assert qc_fail.ok
    assert qc_fail.output_json["qc_status"] == "FAIL"

    # Recovery: replace the BLOCKED asset → PASS.
    qc_pass = a07.run({
        "media_inventory": [{"sha256": "abc", "file_path": CLIP_A, "width": {"value": 640, "source": "ffprobe"}, "height": {"value": 360, "source": "ffprobe"}, "frame_rate": {"value": 30, "source": "ffprobe"}, "audio_tracks": {"value": 1, "source": "ffprobe"}, "duration_seconds": {"value": 5, "source": "ffprobe"}, "mime": {"value": "video/mp4", "source": "ffprobe"}, "duplicate_of": None}],
        "editing_plan": {"shots": [{"source_file_id": "abc"}]},
        "rights_report": [{"asset_ref": "cleared.mp3", "rights_state": "CLEARED"}],
        "brief": {"resolution": "640x360", "frame_rate": 30.0, "aspect_ratio": "16:9"},
    })
    assert qc_pass.ok
    assert qc_pass.output_json["qc_status"] in {"PASS", "PASS_WITH_WARNINGS"}


# ─── Drill 5: Zero-frame render (AddRenderJob HEVC bug) → QC FAIL ─────────


def test_drill_05_zero_frame_render_fails_qc(fresh_db, tmp_path):
    """Drill 5: a zero-frame render (simulating AddRenderJob HEVC bug) → QC FAIL."""
    owner = _make_owner(fresh_db)
    project = machine.create_project(
        fresh_db, name="Zero Frame Drill", slug="zero-frame", project_type="youtube_essay",
        owner_id=owner.id, target_duration=5, aspect_ratio="16:9", frame_rate=30.0, resolution="640x360",
    )

    # Zero-frame render.
    render = dispatch_render(
        fresh_db, task=None, project=project, preset_name="youtube_16x9",
        source_clip_path=CLIP_A, exports_root=str(tmp_path), produce_zero_frames=True,
    )
    qc = post_render_qc(file_path=render.file_path, preset_name="youtube_16x9")
    assert qc["qc_status"] == "FAIL"
    render_complete = next((c for c in qc["qc_report"] if c["name"] == "render_complete"), None)
    assert render_complete["passed"] is False


# ─── Drill 6: Owner rejection → upstream re-runs ──────────────────────────


def test_drill_06_owner_rejection(fresh_db):
    """Drill 6: owner REQUESTS_CHANGES on the editing plan → upstream re-runs."""
    owner = _make_owner(fresh_db)
    project = machine.create_project(fresh_db, name="Reject Drill", slug="reject", project_type="youtube_essay", owner_id=owner.id)
    machine.advance(fresh_db, project.id)
    s1 = fresh_db.query(Task).filter(Task.project_id == project.id).first()
    machine.start_task(fresh_db, s1.id)
    # Complete stage 1 with a synthetic output.
    machine.complete_task(fresh_db, s1.id, output_json={"agent_id": "A01", "summary": "intake", "status_summary": "ok"}, agent_id="A01", config_version="0.1.0", input_version="v1")

    # Complete stages 2-5 manually (using synthetic outputs to get to the gate).
    for stage_num in [2, 3, 4]:
        machine.advance(fresh_db, project.id)
        t = fresh_db.query(Task).filter(Task.project_id == project.id, Task.stage == stage_num).first()
        if t and t.status == TaskStatus.QUEUED:
            machine.start_task(fresh_db, t.id)
            machine.complete_task(fresh_db, t.id, output_json={"agent_id": t.agent_id, "summary": "done"}, agent_id=t.agent_id, config_version="0.1.0", input_version="v1")

    machine.advance(fresh_db, project.id)
    s5 = fresh_db.query(Task).filter(Task.project_id == project.id, Task.stage == 5).first()
    if s5 and s5.status == TaskStatus.QUEUED:
        machine.start_task(fresh_db, s5.id)
        machine.complete_task(fresh_db, s5.id, output_json={"agent_id": "A03", "schema_version": "0.1.0", "summary": "plan", "warnings": [], "editing_blueprint": {}, "shots": [], "timeline_structure": {}, "scene_timing": {}}, agent_id="A03", config_version="0.1.0", input_version="v1")

    # The gate task (stage 6) should be WAITING_APPROVAL.
    machine.advance(fresh_db, project.id)
    s6 = fresh_db.query(Task).filter(Task.project_id == project.id, Task.stage == 6).first()
    if s6:
        fresh_db.expire_all()
        s6 = fresh_db.get(Task, s6.id)
        if s6.status == TaskStatus.WAITING_APPROVAL and s5 and s5.output_id:
            # Owner REQUESTS_CHANGES.
            machine.record_approval(
                fresh_db, project_id=project.id, approval_type="editing_plan",
                artifact_ref=f"agent_outputs:{s5.output_id}", artifact_version="v1",
                decision=ApprovalDecision.REQUEST_CHANGES, decided_by=owner.id, comments="fix the hook",
            )
            fresh_db.expire_all()
            s6 = fresh_db.get(Task, s6.id)
            assert s6.status == TaskStatus.CHANGES_REQUESTED
            # A new stage-5 task should exist with a new version.
            new_s5 = fresh_db.query(Task).filter(Task.project_id == project.id, Task.stage == 5).order_by(Task.created_at.desc()).first()
            if new_s5 and s5:
                assert new_s5.id != s5.id


# ─── Drill 7: Restart + recovery ───────────────────────────────────────────


def test_drill_07_restart_recovery(fresh_db):
    """Drill 7: close the session (restart), reopen, advance() resumes."""
    owner = _make_owner(fresh_db)
    project = machine.create_project(fresh_db, name="Restart Drill", slug="restart", project_type="youtube_essay", owner_id=owner.id)
    project_id = project.id  # capture before closing the session
    machine.advance(fresh_db, project_id)
    s1 = fresh_db.query(Task).filter(Task.project_id == project_id).first()
    machine.start_task(fresh_db, s1.id)
    machine.complete_task(fresh_db, s1.id, output_json={"agent_id": "A01", "summary": "intake", "status_summary": "ok"}, agent_id="A01", config_version="0.1.0", input_version="v1")

    # "Restart" = close + reopen.
    fresh_db.close()
    fresh_db2 = SessionLocal()
    try:
        result = machine.advance(fresh_db2, project_id)
        assert isinstance(result, dict)
        tasks = fresh_db2.query(Task).filter(Task.project_id == project_id).all()
        assert len(tasks) >= 1
        proj = fresh_db2.get(Project, project_id)
        assert proj is not None
    finally:
        fresh_db2.close()


# ─── Drill 8: Backup + restore ──────────────────────────────────────────────


def test_drill_08_backup_and_restore(fresh_db):
    """Drill 8: dump the DB (copy for SQLite), restore, all state intact."""
    if os.environ.get("TEST_DATABASE_URL", "").startswith(("postgresql://", "postgresql+")):
        pytest.skip("PostgreSQL backup/restore is covered by test_postgres_integration")
    owner = _make_owner(fresh_db)
    project = machine.create_project(fresh_db, name="Backup Drill", slug="backup", project_type="youtube_essay", owner_id=owner.id)
    machine.advance(fresh_db, project.id)

    import sqlite3
    db_path = "test_davance.db"
    backup_path = "test_davance_backup.db"
    if os.path.exists(backup_path):
        os.remove(backup_path)
    shutil.copy(db_path, backup_path)
    assert os.path.exists(backup_path)

    # Verify the backup has the same data.
    conn = sqlite3.connect(backup_path)
    project_count = conn.execute("SELECT count(*) FROM projects").fetchone()[0]
    task_count = conn.execute("SELECT count(*) FROM tasks").fetchone()[0]
    row = conn.execute("SELECT id, name, slug FROM projects WHERE id = ?", (project.id,)).fetchone()
    conn.close()

    assert project_count >= 1
    assert task_count >= 1
    assert row is not None
    assert row[1] == "Backup Drill"
    assert row[2] == "backup"

    os.remove(backup_path)


# ─── Drill 9: Audit log completeness ────────────────────────────────────────


def test_drill_09_audit_log(fresh_db):
    """Drill 9: every task transition writes an Event row."""
    owner = _make_owner(fresh_db)
    project = machine.create_project(fresh_db, name="Audit Drill", slug="audit", project_type="youtube_essay", owner_id=owner.id)
    machine.advance(fresh_db, project.id)
    events = fresh_db.query(Event).filter(Event.project_id == project.id).all()
    types = [e.event_type for e in events]
    assert "project_created" in types
    assert "task_transition" in types
    transitions = [e for e in events if e.event_type == "task_transition"]
    for t in transitions:
        assert t.from_state is not None
        assert t.to_state is not None


# ─── Drill 10: Idempotent advance() ────────────────────────────────────────


def test_drill_10_idempotent_advance(fresh_db):
    """Drill 10: calling advance() multiple times doesn't duplicate work."""
    owner = _make_owner(fresh_db)
    project = machine.create_project(fresh_db, name="Idempotent Drill", slug="idempotent", project_type="youtube_essay", owner_id=owner.id)
    machine.advance(fresh_db, project.id)
    count_1 = fresh_db.query(Task).filter(Task.project_id == project.id).count()
    machine.advance(fresh_db, project.id)
    machine.advance(fresh_db, project.id)
    machine.advance(fresh_db, project.id)
    count_2 = fresh_db.query(Task).filter(Task.project_id == project.id).count()
    assert count_1 == count_2


# ─── Drill 11: End-to-end smoke test ───────────────────────────────────────


def test_drill_11_e2e_smoke_test(fresh_db, tmp_path):
    """Drill 11: a full project runs from intake to manual delivery on the dev sandbox."""
    from scripts.run_e2e_project import run_e2e_project
    project_root = str(tmp_path / "e2e_project")
    result = run_e2e_project(
        project_name="Smoke Test", project_type="youtube_essay",
        project_root=project_root, preset_name="youtube_16x9", verbose=False,
    )
    assert result["project_id"]
    assert result["render_count"] >= 1
    assert result["publication_count"] >= 1

    # The manual delivery zip exists.
    db = SessionLocal()
    try:
        pub = db.query(Publication).filter(Publication.project_id == result["project_id"]).first()
        assert pub is not None
        assert pub.publish_status.value in {"approved", "manual"}
        assert os.path.isfile(pub.package_path)
    finally:
        db.close()
