"""Post-Production Automation tests — Task 05.

Tests:
  A04: Grade version management, CDL values, grade not locked without approval.
  A05: Template validation, timeline insertion commands.
  A06: Audio cleanup pipeline (afftdn + loudnorm → 48kHz WAV), level report,
       timeline markers, processed copies not in 03_Audio.
  A08: License expiry tracking (expired → BLOCKED), evidence upload,
       AI-generated identification, PENDING/BLOCKED blocks render.
  Rights enforcement: PENDING/BLOCKED in A07 pre-render QC.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from datetime import datetime, timedelta, timezone

import pytest

from app.config import get_settings
get_settings.cache_clear()

from app.db.base import Base, SessionLocal, engine, init_db
from app.db.models import Project, ProjectAsset, User, UserRole
from app.media import engine as media_engine
from app.agents.a04_real import A04Real
from app.agents.a05_real import A05Real, KNOWN_FUSION_TEMPLATES
from app.agents.a06_real import A06Real
from app.agents.a07_real import A07Real
from app.agents.a08_real import A08Real
from app.agents.validator import validate_output
from app.tests._fixtures import ensure_fixtures

CLIP_A, CLIP_B, CLIP_C = ensure_fixtures()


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


# ─── A04: Color Grading ──────────────────────────────────────────────────


def test_a04_produces_cdl_values():
    """A04 produces CDL (slope, offset, power, saturation) per shot."""
    from app.media import engine
    a04 = A04Real()
    result = a04.run({
        "media_inventory": [
            {
                "sha256": engine.compute_sha256(CLIP_A),
                "file_path": CLIP_A,
                "duration_seconds": {"value": 5, "source": "ffprobe"},
                "width": {"value": 640, "source": "ffprobe"},
                "height": {"value": 360, "source": "ffprobe"},
                "frame_rate": {"value": 30, "source": "ffprobe"},
                "audio_tracks": {"value": 1, "source": "ffprobe"},
                "mime": {"value": "video/mp4", "source": "ffprobe"},
                "duplicate_of": None, "scene_cuts": None,
            }
        ],
        "editing_plan": {},
        "brief": {"type": "youtube_essay", "name": "Test"},
    })
    assert result.ok, result.error
    plan = result.output_json["color_correction_plan"]
    assert "cdl" in plan
    assert len(plan["cdl"]) >= 1
    cdl = plan["cdl"][0]
    assert "slope" in cdl
    assert "offset" in cdl
    assert "power" in cdl
    assert "saturation" in cdl


def test_a04_grade_not_locked_without_approval():
    """A04's grade_locked is False (never auto-lock without owner approval)."""
    from app.media import engine
    a04 = A04Real()
    result = a04.run({
        "media_inventory": [
            {
                "sha256": engine.compute_sha256(CLIP_A),
                "file_path": CLIP_A,
                "duration_seconds": {"value": 5, "source": "ffprobe"},
                "width": {"value": 640, "source": "ffprobe"},
                "height": {"value": 360, "source": "ffprobe"},
                "frame_rate": {"value": 30, "source": "ffprobe"},
                "audio_tracks": {"value": 1, "source": "ffprobe"},
                "mime": {"value": "video/mp4", "source": "ffprobe"},
                "duplicate_of": None, "scene_cuts": None,
            }
        ],
        "editing_plan": {}, "brief": {"type": "youtube_essay", "name": "Test"},
    })
    assert result.ok
    plan = result.output_json["color_correction_plan"]
    assert plan["grade_locked"] is False
    assert plan["grade_version"] == "v1"


# ─── A05: Fusion ────────────────────────────────────────────────────────


def test_a05_templates_are_in_allow_list():
    """All A05 template recommendations are in the KNOWN_FUSION_TEMPLATES allow-list."""
    a05 = A05Real()
    result = a05.run({"editing_plan": {}, "brief": {"type": "youtube_essay", "name": "Test"}})
    assert result.ok
    fw = result.output_json["fusion_workflow"]
    assert fw["intro_template"] in KNOWN_FUSION_TEMPLATES
    assert fw["outro_template"] in KNOWN_FUSION_TEMPLATES
    assert fw["title_template"] in KNOWN_FUSION_TEMPLATES
    assert fw["lower_third_template"] in KNOWN_FUSION_TEMPLATES


def test_a05_template_validation_command_exists():
    """The controller has a validate_template command."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent.parent / "resolve_controller"))
    from controller.adapter import _HANDLERS
    assert "validate_template" in _HANDLERS
    assert "insert_title" in _HANDLERS
    assert "apply_cdl" in _HANDLERS


def test_a05_no_delete_in_handlers():
    """No delete command in the controller handlers."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent.parent / "resolve_controller"))
    from controller.adapter import _HANDLERS
    for cmd in _HANDLERS:
        assert "delete" not in cmd.lower()


# ─── A06: Audio ────────────────────────────────────────────────────────


def test_a06_produces_processed_audio_copies():
    """A06 produces processed WAV copies in 06_AI_Assets/processed_audio."""
    from app.media import engine
    with tempfile.TemporaryDirectory() as tmp:
        media_engine.init_project_folders(tmp)
        a06 = A06Real()
        result = a06.run({
            "media_inventory": [
                {
                    "sha256": engine.compute_sha256(CLIP_A),
                    "file_path": CLIP_A,
                    "duration_seconds": {"value": 5, "source": "ffprobe"},
                    "width": {"value": 640, "source": "ffprobe"},
                    "height": {"value": 360, "source": "ffprobe"},
                    "frame_rate": {"value": 30, "source": "ffprobe"},
                    "audio_tracks": {"value": 1, "source": "ffprobe"},
                    "mime": {"value": "video/mp4", "source": "ffprobe"},
                    "duplicate_of": None, "scene_cuts": None,
                }
            ],
            "rights_report": [],
            "brief": {"type": "youtube_essay"},
            "project_root": tmp,
        })
        assert result.ok, result.error
        plan = result.output_json["audio_editing_plan"]
        assert "processed_audio_files" in plan
        assert len(plan["processed_audio_files"]) >= 1
        processed = plan["processed_audio_files"][0]
        assert "06_AI_Assets" in processed["processed_path"]
        assert "processed_audio" in processed["processed_path"]
        # The processed file should exist.
        assert os.path.isfile(processed["processed_path"])
        # 48kHz sample rate.
        assert plan["sample_rate"] == 48000
        assert plan["format"] == "pcm_s16le"


def test_a06_does_not_modify_original():
    """A06's audio cleanup does NOT modify the original file."""
    from app.media import engine
    original_size = os.path.getsize(CLIP_A)
    with tempfile.TemporaryDirectory() as tmp:
        a06 = A06Real()
        result = a06.run({
            "media_inventory": [
                {
                    "sha256": engine.compute_sha256(CLIP_A),
                    "file_path": CLIP_A,
                    "duration_seconds": {"value": 5, "source": "ffprobe"},
                    "width": {"value": 640, "source": "ffprobe"},
                    "height": {"value": 360, "source": "ffprobe"},
                    "frame_rate": {"value": 30, "source": "ffprobe"},
                    "audio_tracks": {"value": 1, "source": "ffprobe"},
                    "mime": {"value": "video/mp4", "source": "ffprobe"},
                    "duplicate_of": None, "scene_cuts": None,
                }
            ],
            "rights_report": [],
            "brief": {"type": "youtube_essay"},
            "project_root": tmp,
        })
    # The original is unchanged.
    assert os.path.getsize(CLIP_A) == original_size


def test_a06_produces_audio_level_report():
    """A06 produces a detailed audio level report with measured values."""
    from app.media import engine
    with tempfile.TemporaryDirectory() as tmp:
        a06 = A06Real()
        result = a06.run({
            "media_inventory": [
                {
                    "sha256": engine.compute_sha256(CLIP_A),
                    "file_path": CLIP_A,
                    "duration_seconds": {"value": 5, "source": "ffprobe"},
                    "width": {"value": 640, "source": "ffprobe"},
                    "height": {"value": 360, "source": "ffprobe"},
                    "frame_rate": {"value": 30, "source": "ffprobe"},
                    "audio_tracks": {"value": 1, "source": "ffprobe"},
                    "mime": {"value": "video/mp4", "source": "ffprobe"},
                    "duplicate_of": None, "scene_cuts": None,
                }
            ],
            "rights_report": [],
            "brief": {"type": "youtube_essay"},
            "project_root": tmp,
        })
        assert result.ok
        assert "audio_level_report" in result.output_json
        report = result.output_json["audio_level_report"]
        assert len(report) >= 1
        entry = report[0]
        assert entry["rms"]["source"] == "librosa"
        assert entry["loudness_lufs"]["source"] == "pyloudnorm"


def test_a06_produces_timeline_markers():
    """A06 produces timeline markers for manual-assisted mixing."""
    from app.media import engine
    with tempfile.TemporaryDirectory() as tmp:
        a06 = A06Real()
        result = a06.run({
            "media_inventory": [
                {
                    "sha256": engine.compute_sha256(CLIP_A),
                    "file_path": CLIP_A,
                    "duration_seconds": {"value": 5, "source": "ffprobe"},
                    "width": {"value": 640, "source": "ffprobe"},
                    "height": {"value": 360, "source": "ffprobe"},
                    "frame_rate": {"value": 30, "source": "ffprobe"},
                    "audio_tracks": {"value": 1, "source": "ffprobe"},
                    "mime": {"value": "video/mp4", "source": "ffprobe"},
                    "duplicate_of": None, "scene_cuts": None,
                }
            ],
            "rights_report": [], "brief": {"type": "youtube_essay"},
            "project_root": tmp,
        })
        assert result.ok
        blueprint = result.output_json["sound_design_blueprint"]
        assert "timeline_markers" in blueprint
        assert len(blueprint["timeline_markers"]) >= 1
        marker = blueprint["timeline_markers"][0]
        assert marker["color"] == "Blue"
        assert "Audio Mix" in marker["name"]
        assert "LUFS" in marker["note"]


# ─── A08: Rights ────────────────────────────────────────────────────────


def test_a08_license_expiry_blocks_cleared_asset():
    """An expired license changes CLEARED to BLOCKED."""
    a08 = A08Real()
    # Set an expiry date in the past.
    past_date = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as ev:
        ev.write(b"license text")
        ev_path = ev.name
    try:
        result = a08.run({
            "assets": [
                {
                    "asset_ref": "music.mp3",
                    "license_type": "CC-BY-4.0",
                    "evidence_pointer": ev_path,
                    "commercial_use": True,
                    "expires_at": past_date,
                }
            ],
            "project_root": "",
        })
        assert result.ok
        report = result.output_json["rights_report"]
        assert report[0]["rights_state"] == "BLOCKED"
        assert report[0]["license_expired"] is True
        assert "expired" in (report[0]["risk_note"] or "").lower()
    finally:
        os.unlink(ev_path)


def test_a08_non_expired_license_stays_cleared():
    """A non-expired license stays CLEARED."""
    a08 = A08Real()
    future_date = (datetime.now(timezone.utc) + timedelta(days=365)).isoformat()
    with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as ev:
        ev.write(b"license text")
        ev_path = ev.name
    try:
        result = a08.run({
            "assets": [
                {
                    "asset_ref": "music.mp3",
                    "license_type": "CC-BY-4.0",
                    "evidence_pointer": ev_path,
                    "commercial_use": True,
                    "expires_at": future_date,
                }
            ],
            "project_root": "",
        })
        assert result.ok
        report = result.output_json["rights_report"]
        assert report[0]["rights_state"] == "CLEARED_WITH_ATTRIBUTION"
        assert report[0]["license_expired"] is False
    finally:
        os.unlink(ev_path)


def test_a08_no_expiry_date_stays_cleared():
    """No expiry date → no expiry check → stays CLEARED."""
    a08 = A08Real()
    with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as ev:
        ev.write(b"license text")
        ev_path = ev.name
    try:
        result = a08.run({
            "assets": [
                {
                    "asset_ref": "music.mp3",
                    "license_type": "CC-BY-4.0",
                    "evidence_pointer": ev_path,
                    "commercial_use": True,
                }
            ],
            "project_root": "",
        })
        assert result.ok
        report = result.output_json["rights_report"]
        assert report[0]["rights_state"] == "CLEARED_WITH_ATTRIBUTION"
        assert report[0]["license_expired"] is False
    finally:
        os.unlink(ev_path)


def test_a08_ai_generated_identification():
    """A08 identifies AI-generated assets (06_AI_Assets folder)."""
    a08 = A08Real()
    result = a08.run({
        "assets": [
            {"asset_ref": "06_AI_Assets/avatar.mp4", "license_type": "owner-owned", "evidence_pointer": None},
            {"asset_ref": "02_Raw_Footage/clip.mp4", "license_type": "owner-owned", "evidence_pointer": None},
        ],
        "project_root": "",
    })
    assert result.ok
    report = result.output_json["rights_report"]
    assert report[0]["ai_generated"] is True
    assert report[1]["ai_generated"] is False


# ─── Rights enforcement: PENDING/BLOCKED blocks render ──────────────────


def test_a07_blocks_render_on_blocked_asset():
    """A07 pre-render QC FAILs when a BLOCKED asset is in the rights report."""
    a07 = A07Real()
    result = a07.run({
        "media_inventory": [
            {
                "sha256": "abc", "file_path": CLIP_A,
                "width": {"value": 640, "source": "ffprobe"},
                "height": {"value": 360, "source": "ffprobe"},
                "frame_rate": {"value": 30, "source": "ffprobe"},
                "audio_tracks": {"value": 1, "source": "ffprobe"},
                "duration_seconds": {"value": 5, "source": "ffprobe"},
                "mime": {"value": "video/mp4", "source": "ffprobe"},
                "duplicate_of": None,
            }
        ],
        "editing_plan": {"shots": [{"source_file_id": "abc"}]},
        "rights_report": [{"asset_ref": "blocked.mp3", "rights_state": "BLOCKED"}],
        "brief": {"resolution": "640x360", "frame_rate": 30.0, "aspect_ratio": "16:9"},
    })
    assert result.ok
    assert result.output_json["qc_status"] == "FAIL"
    rights_check = next((c for c in result.output_json["qc_report"] if c["name"] == "rights_cleared"), None)
    assert rights_check is not None
    assert rights_check["passed"] is False


def test_a07_blocks_render_on_pending_asset():
    """A07 pre-render QC fails or warns when a PENDING asset is in the rights report."""
    a07 = A07Real()
    result = a07.run({
        "media_inventory": [
            {
                "sha256": "abc", "file_path": CLIP_A,
                "width": {"value": 640, "source": "ffprobe"},
                "height": {"value": 360, "source": "ffprobe"},
                "frame_rate": {"value": 30, "source": "ffprobe"},
                "audio_tracks": {"value": 1, "source": "ffprobe"},
                "duration_seconds": {"value": 5, "source": "ffprobe"},
                "mime": {"value": "video/mp4", "source": "ffprobe"},
                "duplicate_of": None,
            }
        ],
        "editing_plan": {"shots": [{"source_file_id": "abc"}]},
        "rights_report": [{"asset_ref": "pending.mp3", "rights_state": "PENDING"}],
        "brief": {"resolution": "640x360", "frame_rate": 30.0, "aspect_ratio": "16:9"},
    })
    assert result.ok
    # PENDING should cause PASS_WITH_WARNINGS or FAIL (not PASS).
    assert result.output_json["qc_status"] != "PASS"


def test_a07_passes_when_all_rights_cleared():
    """A07 pre-render QC passes when all rights are CLEARED."""
    a07 = A07Real()
    result = a07.run({
        "media_inventory": [
            {
                "sha256": "abc", "file_path": CLIP_A,
                "width": {"value": 640, "source": "ffprobe"},
                "height": {"value": 360, "source": "ffprobe"},
                "frame_rate": {"value": 30, "source": "ffprobe"},
                "audio_tracks": {"value": 1, "source": "ffprobe"},
                "duration_seconds": {"value": 5, "source": "ffprobe"},
                "mime": {"value": "video/mp4", "source": "ffprobe"},
                "duplicate_of": None,
            }
        ],
        "editing_plan": {"shots": [{"source_file_id": "abc"}]},
        "rights_report": [{"asset_ref": "cleared.mp3", "rights_state": "CLEARED"}],
        "brief": {"resolution": "640x360", "frame_rate": 30.0, "aspect_ratio": "16:9"},
    })
    assert result.ok
    assert result.output_json["qc_status"] in {"PASS", "PASS_WITH_WARNINGS"}


# ─── Original media unchanged ───────────────────────────────────────────


def test_original_media_unchanged_after_all_processing():
    """After running A04 + A06, the original media is unchanged."""
    from app.media import engine
    original_size = os.path.getsize(CLIP_A)
    original_mtime = os.path.getmtime(CLIP_A)

    with tempfile.TemporaryDirectory() as tmp:
        media_engine.init_project_folders(tmp)
        media_inv = [
            {
                "sha256": engine.compute_sha256(CLIP_A),
                "file_path": CLIP_A,
                "duration_seconds": {"value": 5, "source": "ffprobe"},
                "width": {"value": 640, "source": "ffprobe"},
                "height": {"value": 360, "source": "ffprobe"},
                "frame_rate": {"value": 30, "source": "ffprobe"},
                "audio_tracks": {"value": 1, "source": "ffprobe"},
                "mime": {"value": "video/mp4", "source": "ffprobe"},
                "duplicate_of": None, "scene_cuts": None,
            }
        ]
        # Run A04 (color).
        A04Real().run({"media_inventory": media_inv, "editing_plan": {}, "brief": {"type": "youtube_essay", "name": "T"}})
        # Run A06 (audio).
        A06Real().run({"media_inventory": media_inv, "rights_report": [], "brief": {"type": "youtube_essay"}, "project_root": tmp})

    assert os.path.getsize(CLIP_A) == original_size
    assert os.path.getmtime(CLIP_A) == original_mtime
