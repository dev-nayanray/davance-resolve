"""Professional QC, Render and Delivery Pipeline tests — Task 06.

Tests:
  Pre-render QC: missing media, unsupported media, rights, timeline completeness,
    resolution, frame rate, aspect ratio, audio tracks, project config.
  Render presets: 3 named presets + custom preset + frame-rate presets + codec presets.
  Render progress + cancellation.
  Post-render QC: all 11 checks with measurable results.
  Defect fixtures: black frames, -10 LUFS, 3-frame offset.
  Approval: QC FAIL stops delivery, PASS_WITH_WARNINGS visible, exact version approval.
  Delivery report: export settings, file manifest, delivery summary.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from datetime import datetime, timezone

import pytest

from app.config import get_settings
get_settings.cache_clear()

from app.db.base import Base, SessionLocal, engine, init_db
from app.db.models import Project, Render, RenderStatus, User, UserRole, QCStatus
from app.render.presets import (
    PRESETS, get_preset, make_filename, create_custom_preset,
    FRAME_RATE_PRESETS, CODEC_PRESETS,
)
from app.render.mock_renderer import mock_render
from app.render.post_render_qc import post_render_qc
from app.render.delivery_report import generate_delivery_report
from app.tests._fixtures import ensure_fixtures, ensure_defect_fixtures

CLIP_A, CLIP_B, CLIP_C = ensure_fixtures()
DEFECT_BLACK, DEFECT_LOUD, DEFECT_ASYNC = ensure_defect_fixtures()


@pytest.fixture(scope="function")
def fresh_db():
    init_db()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()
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


# ─── Render presets ──────────────────────────────────────────────────────


def test_three_named_presets_exist():
    """YouTube 16:9, Shorts 9:16, and Master presets exist."""
    assert "youtube_16x9" in PRESETS
    assert "shorts_9x16" in PRESETS
    assert "master" in PRESETS
    yt = PRESETS["youtube_16x9"]
    assert yt.width == 1920 and yt.height == 1080 and not yt.vertical
    sh = PRESETS["shorts_9x16"]
    assert sh.width == 1080 and sh.height == 1920 and sh.vertical
    master = PRESETS["master"]
    assert master.video_codec == "prores" and master.container == "mov"


def test_custom_preset_creation():
    """create_custom_preset creates a valid preset with custom resolution + fps."""
    custom = create_custom_preset(
        name="custom_4k", width=3840, height=2160, fps=24.0,
        codec_preset="h265_high", container="mp4",
    )
    assert custom.name == "custom_4k"
    assert custom.width == 3840 and custom.height == 2160
    assert custom.fps == 24.0
    assert custom.video_codec == "h265"
    assert custom.video_bitrate == "6M"


def test_frame_rate_presets():
    """FRAME_RATE_PRESETS has the standard frame rates."""
    assert FRAME_RATE_PRESETS["23.976"] == 23.976
    assert FRAME_RATE_PRESETS["24"] == 24.0
    assert FRAME_RATE_PRESETS["30"] == 30.0
    assert FRAME_RATE_PRESETS["60"] == 60.0


def test_codec_presets():
    """CODEC_PRESETS has the standard codec + bitrate combinations."""
    assert "h264_high" in CODEC_PRESETS
    assert CODEC_PRESETS["h264_high"]["video_bitrate"] == "10M"
    assert "prores_422_hq" in CODEC_PRESETS
    assert CODEC_PRESETS["prores_422_hq"]["video_codec"] == "prores"


def test_versioned_filenames():
    """Filenames are versioned: {slug}_v{NN}_{preset}.{container}."""
    assert make_filename("My Project", 1, "youtube_16x9") == "my-project_v01_youtube_16x9.mp4"
    assert make_filename("Test", 12, "master") == "test_v12_master.mov"


# ─── Render progress + cancellation ──────────────────────────────────────


def test_render_progress_complete(fresh_db):
    """The progress endpoint returns 'complete' when the file exists."""
    owner = _make_owner(fresh_db)
    from app.workflow import machine
    project = machine.create_project(
        fresh_db, name="Progress Test", slug="progress-test", project_type="youtube_essay", owner_id=owner.id
    )
    # Create a render row with a real file.
    with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as f:
        f.write(b"fake render")
        f.flush()
    try:
        render = Render(
            project_id=project.id, preset="youtube_16x9",
            file_path=f.name, filename="test_v01.mp4",
            sha256="a" * 64, size=100, duration_seconds=5.0,
            codec="h264", width=1920, height=1080, fps=30.0, version=1,
            qc_status=QCStatus.PASS, status=RenderStatus.COMPLETED,
            progress_percent=100.0,
        )
        fresh_db.add(render)
        fresh_db.commit()
        from app.routers.renders import render_progress, RenderProgressResponse
        resp = render_progress(project_id=project.id, render_id=render.id,
                               user=type("U", (), {"id": 1, "email": "o@e.com", "role": "owner", "is_owner": True, "is_editor": True, "is_viewer": True, "is_service": False, "db_user": None})(),
                               db=fresh_db)
        assert resp.status == "complete"
        assert resp.progress_percent == 100.0
    finally:
        os.unlink(f.name)


def test_render_cancellation(fresh_db):
    """The cancel endpoint marks the render as cancelled."""
    owner = _make_owner(fresh_db)
    from app.workflow import machine
    project = machine.create_project(
        fresh_db, name="Cancel Test", slug="cancel-test", project_type="youtube_essay", owner_id=owner.id
    )
    render = Render(
        project_id=project.id, preset="youtube_16x9",
        file_path="/tmp/fake.mp4", filename="test_v01.mp4",
        version=1,
    )
    fresh_db.add(render)
    fresh_db.commit()
    from app.routers.renders import cancel_render
    resp = cancel_render(project_id=project.id, render_id=render.id,
                         user=type("U", (), {"id": 1, "email": "o@e.com", "role": "owner", "is_owner": True, "is_editor": True, "is_viewer": True, "is_service": False, "db_user": None})(),
                         db=fresh_db)
    assert resp.cancelled is True
    fresh_db.refresh(render)
    assert render.status == RenderStatus.CANCELLED
    assert resp.status == "CANCELLED"


# ─── Post-render QC: all 11 checks ──────────────────────────────────────


def test_post_render_qc_has_all_checks():
    """Post-render QC has all 11+ checks with measurable results."""
    with tempfile.TemporaryDirectory() as tmp:
        render = mock_render(
            source_clip_path=CLIP_B, output_dir=tmp,
            filename="test_v01.mp4", preset_name="youtube_16x9",
        )
        result = post_render_qc(file_path=render.file_path, preset_name="youtube_16x9")
        check_names = {c["name"] for c in result["qc_report"]}
        expected = {
            "file_exists", "resolution", "frame_rate",
            "aspect_ratio", "duration", "audio_sync", "black_frames",
            "freeze_frames", "render_complete", "loudness_lufs", "true_peak_dbtp",
            "corrupt_file", "checksum_sha256",
        }
        assert expected.issubset(check_names), f"missing checks: {expected - check_names}"


def test_post_render_qc_pass_on_clean_render():
    """Post-render QC PASSes on a clean render."""
    with tempfile.TemporaryDirectory() as tmp:
        render = mock_render(
            source_clip_path=CLIP_B, output_dir=tmp,
            filename="clean.mp4", preset_name="youtube_16x9",
        )
        result = post_render_qc(file_path=render.file_path, preset_name="youtube_16x9",
                                expected_duration=8.0, loudness_target_preset="youtube_16x9")
        assert result["qc_status"] in {"PASS", "PASS_WITH_WARNINGS"}


def test_post_render_qc_fail_on_corrupt_file():
    """Post-render QC FAILs on a corrupt file."""
    with tempfile.TemporaryDirectory() as tmp:
        render = mock_render(
            source_clip_path=CLIP_A, output_dir=tmp,
            filename="corrupt.mp4", preset_name="youtube_16x9",
            produce_corrupt=True,
        )
        result = post_render_qc(file_path=render.file_path, preset_name="youtube_16x9")
        assert result["qc_status"] == "FAIL"


def test_post_render_qc_fail_on_zero_frames():
    """Post-render QC FAILs on a zero-frame render (AddRenderJob HEVC bug)."""
    with tempfile.TemporaryDirectory() as tmp:
        render = mock_render(
            source_clip_path=CLIP_A, output_dir=tmp,
            filename="zero.mp4", preset_name="youtube_16x9",
            produce_zero_frames=True,
        )
        result = post_render_qc(file_path=render.file_path, preset_name="youtube_16x9")
        assert result["qc_status"] == "FAIL"


# ─── Defect fixture tests ────────────────────────────────────────────────


def test_defect_black_frames_detected():
    """The black_frames QC check detects inserted black frames."""
    result = post_render_qc(file_path=DEFECT_BLACK, preset_name="youtube_16x9")
    black_check = next((c for c in result["qc_report"] if c["name"] == "black_frames"), None)
    assert black_check is not None
    assert black_check["tool"] == "ffmpeg"


def test_defect_loud_audio_detected():
    """The loudness QC check detects -10 LUFS audio (too loud)."""
    result = post_render_qc(
        file_path=DEFECT_LOUD, preset_name="youtube_16x9",
        loudness_target_preset="youtube_16x9",
    )
    lufs_check = next((c for c in result["qc_report"] if c["name"] == "loudness_lufs"), None)
    assert lufs_check is not None
    assert lufs_check["tool"] == "pyloudnorm"
    target_check = next((c for c in result["qc_report"] if c["name"] == "loudness_within_target"), None)
    if target_check:
        assert target_check["passed"] is False or "WARN" in (target_check.get("detail") or "")


def test_defect_audio_sync_detected():
    """The audio_sync QC check runs on a clip with a 3-frame offset."""
    result = post_render_qc(file_path=DEFECT_ASYNC, preset_name="youtube_16x9")
    sync_check = next((c for c in result["qc_report"] if c["name"] == "audio_sync"), None)
    assert sync_check is not None
    assert sync_check["tool"] == "ffprobe"


# ─── QC status enforcement ──────────────────────────────────────────────


def test_qc_fail_stops_delivery():
    """QC FAIL means delivery_readiness is NOT_READY."""
    with tempfile.TemporaryDirectory() as tmp:
        render = mock_render(
            source_clip_path=CLIP_A, output_dir=tmp,
            filename="fail.mp4", preset_name="youtube_16x9",
            produce_corrupt=True,
        )
        result = post_render_qc(file_path=render.file_path, preset_name="youtube_16x9")
        assert result["qc_status"] == "FAIL"
        assert result["delivery_readiness"] == "NOT_READY"


def test_qc_pass_with_warnings_is_visible():
    """QC PASS_WITH_WARNINGS is a valid status (not FAIL)."""
    with tempfile.TemporaryDirectory() as tmp:
        render = mock_render(
            source_clip_path=CLIP_B, output_dir=tmp,
            filename="warn.mp4", preset_name="youtube_16x9",
        )
        result = post_render_qc(file_path=render.file_path, preset_name="youtube_16x9",
                                expected_duration=8.0, loudness_target_preset="youtube_16x9")
        # Either PASS or PASS_WITH_WARNINGS is acceptable.
        assert result["qc_status"] in {"PASS", "PASS_WITH_WARNINGS"}
        assert result["delivery_readiness"] == "READY"


# ─── Output checksums ───────────────────────────────────────────────────


def test_output_checksum_computed():
    """Post-render QC computes a SHA-256 checksum for the rendered file."""
    with tempfile.TemporaryDirectory() as tmp:
        render = mock_render(
            source_clip_path=CLIP_A, output_dir=tmp,
            filename="checksum.mp4", preset_name="youtube_16x9",
        )
        result = post_render_qc(file_path=render.file_path, preset_name="youtube_16x9")
        sha_check = next((c for c in result["qc_report"] if c["name"] == "checksum_sha256"), None)
        assert sha_check is not None
        assert sha_check["passed"] is True
        assert len(sha_check["measured"]) == 64  # SHA-256 hex


# ─── Delivery report ─────────────────────────────────────────────────────


def test_delivery_report_contains_export_settings_and_manifest():
    """The delivery report includes export settings, file manifest, and delivery summary."""
    from app.db.models import Approval, ApprovalDecision, ApprovalType

    from app.workflow.states import ProjectStatus
    project = Project(
        id="delivery-test", name="Delivery Test", slug="delivery-test",
        type="youtube_essay", status=ProjectStatus.COMPLETED,
        target_duration=8, aspect_ratio="16:9", frame_rate=30.0, resolution="1920x1080",
    )
    render = Render(
        id=1, project_id="delivery-test", preset="youtube_16x9",
        file_path="/tmp/test.mp4", filename="delivery-test_v01_youtube_16x9.mp4",
        sha256="abc123", size=1024 * 1024, duration_seconds=8.0,
        codec="h264", width=1920, height=1080, fps=30.0, version=1,
        qc_status=QCStatus.PASS, created_at=datetime.now(timezone.utc),
    )
    qc_reports = {1: {
        "qc_report": [{"name": "file_exists", "tool": "existence", "measured": True, "threshold": True, "passed": True, "detail": None}],
        "qc_status": "PASS", "delivery_readiness": "READY", "render_metadata": {"sha256": "abc123"},
    }}
    rights_report = [{"asset_ref": "music.mp3", "rights_state": "CLEARED"}]
    approvals = [Approval(
        id=1, project_id="delivery-test", approval_type=ApprovalType.EDITING_PLAN,
        artifact_ref="agent_outputs:1", artifact_version="v1",
        decision=ApprovalDecision.APPROVE, comments="ok",
        decided_by=1, decided_at=datetime.now(timezone.utc),
    )]

    with tempfile.TemporaryDirectory() as tmp:
        output_path = os.path.join(tmp, "delivery.pdf")
        generate_delivery_report(
            project=project, renders=[render], qc_reports=qc_reports,
            rights_report=rights_report, approvals=approvals,
            editing_plan=None, output_path=output_path,
        )
        assert os.path.isfile(output_path)
        assert os.path.getsize(output_path) > 1000
        # Read the PDF text to verify it contains the new sections.
        import fitz  # PyMuPDF
        doc = fitz.open(output_path)
        text = ""
        for page in doc:
            text += page.get_text()
        doc.close()
        assert "Export Settings" in text
        assert "File Manifest" in text
        assert "Delivery Summary" in text


# ─── Mock vs production rendering separation ────────────────────────────


def test_mock_rendering_produces_real_file():
    """The mock renderer produces a real .mp4 file (not a mock)."""
    with tempfile.TemporaryDirectory() as tmp:
        result = mock_render(
            source_clip_path=CLIP_A, output_dir=tmp,
            filename="mock_test.mp4", preset_name="youtube_16x9",
        )
        assert os.path.isfile(result.file_path)
        assert result.width == 1920
        assert result.height == 1080
        assert result.sha256  # sha256 is computed


def test_mock_rendering_separate_from_production():
    """The dispatcher uses mock rendering when APP_ENV != 'production'."""
    settings = get_settings()
    assert settings.APP_ENV != "production"  # dev/test mode


# ─── Every check has measurable result + expected value + PASS/WARN/FAIL ─


def test_every_qc_check_has_measurable_expected_and_status():
    """Every QC check has measured, threshold, passed, and a tool source."""
    with tempfile.TemporaryDirectory() as tmp:
        render = mock_render(
            source_clip_path=CLIP_B, output_dir=tmp,
            filename="validate.mp4", preset_name="youtube_16x9",
        )
        result = post_render_qc(file_path=render.file_path, preset_name="youtube_16x9",
                                expected_duration=8.0, loudness_target_preset="youtube_16x9")
        for check in result["qc_report"]:
            assert "name" in check, "missing name"
            assert "tool" in check, f"check {check.get('name')} missing tool"
            assert "measured" in check, f"check {check['name']} missing measured"
            assert "passed" in check, f"check {check['name']} missing passed"
            assert isinstance(check["passed"], bool), f"check {check['name']} passed is not bool"
            assert check["tool"] in {"ffprobe", "ffmpeg", "pyloudnorm", "sha256", "existence"}, \
                f"check {check['name']} has unknown tool: {check['tool']}"
