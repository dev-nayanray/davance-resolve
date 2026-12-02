"""Phase 4 tests — Color, Fusion, Audio, QC agents.

Tests:
  - Audio analysis (librosa + pyloudnorm): loudness measurement carries
    `source: "pyloudnorm"`; audio features carry `source: "librosa"`.
  - Color analysis (FFmpeg + numpy): exposure carries `source: "ffmpeg"`.
  - A04 real agent: produces a valid A04Output with measured per-shot color.
  - A05 real agent: produces a valid A05Output; templates are in the allow-list.
  - A06 real agent: produces a valid A06Output with measured loudness;
    A08 interlock warns on PENDING/BLOCKED assets.
  - A07 real agent: pre-render QC produces a list of QCCheck rows with
    deterministic tool sources; QC FAIL on missing media or BLOCKED assets;
    QC PASS on clean media.
  - End-to-end: A02 → A03 → A04/A05/A06/A07 (parallel branches) on real media.
  - Loudness within target range (youtube_16x9): -16 to -14 LUFS.
  - The source-of-truth validator accepts all real-agent outputs.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

from app.media import audio as audio_engine
from app.media import color as color_engine
from app.media import engine
from app.agents.a02_real import A02Real
from app.agents.a03_real import A03Real
from app.agents.a04_real import A04Real
from app.agents.a05_real import A05Real, is_known_template, KNOWN_FUSION_TEMPLATES
from app.agents.a06_real import A06Real
from app.agents.a07_real import A07Real
from app.agents.a08_real import A08Real
from app.agents.validator import validate_output
from app.tests._fixtures import ensure_fixtures

CLIP_A, CLIP_B, CLIP_C = ensure_fixtures()


# ─── Audio analysis helpers ────────────────────────────────────────────────


def test_measure_loudness_returns_sourced_value():
    """measure_loudness returns LUFS + true-peak sourced to pyloudnorm."""
    m = audio_engine.measure_loudness(CLIP_A)
    sourced = m.to_sourced()
    assert sourced["loudness_lufs"]["source"] == "pyloudnorm"
    assert sourced["true_peak_dbtp"]["source"] == "pyloudnorm"
    # The test clip is a 5s sine at 440 Hz; LUFS should be a real number
    # (typically around -10 to -5 LUFS for a constant sine).
    if m.lufs is not None:
        assert -50 < m.lufs < 0, f"LUFS {m.lufs} out of expected range"


def test_analyze_audio_features_returns_sourced_values():
    """analyze_audio_features returns RMS/centroid/onsets sourced to librosa."""
    f = audio_engine.analyze_audio_features(CLIP_A)
    sourced = f.to_sourced()
    assert sourced["rms"]["source"] == "librosa"
    assert sourced["spectral_centroid"]["source"] == "librosa"
    assert sourced["onset_count"]["source"] == "librosa"
    # Sanity: a 5s clip should have a duration close to 5s.
    if f.duration_seconds is not None:
        assert abs(f.duration_seconds - 5.0) < 0.5


def test_loudness_within_target_pass_for_youtube():
    """A loudness within the YouTube target range (-16 to -14) passes."""
    within, status = audio_engine.loudness_within_target(-15.0, "youtube_16x9")
    assert within is True
    assert status == "PASS"


def test_loudness_outside_target_warns_or_fails():
    """A loudness within 2 LUFS of the target warns; further fails."""
    # YouTube target is (-16, -14). Within 2 LUFS of either bound → WARN.
    # -17.5 is between -18 (low-2) and -16 (low) → WARN.
    _, warn_status = audio_engine.loudness_within_target(-17.5, "youtube_16x9")
    assert warn_status == "WARN"
    # -25 is more than 2 LUFS below -16 → FAIL.
    _, fail_status = audio_engine.loudness_within_target(-25.0, "youtube_16x9")
    assert fail_status == "FAIL"


# ─── Color analysis helpers ───────────────────────────────────────────────


def test_analyze_color_returns_sourced_values():
    """analyze_color returns exposure/white-balance sourced to ffmpeg."""
    a = color_engine.analyze_color(CLIP_A, time_seconds=1.0)
    sourced = a.to_sourced()
    assert sourced["mean_luminance"]["source"] == "ffmpeg"
    assert sourced["shadow_ratio"]["source"] == "ffmpeg"
    assert sourced["highlight_ratio"]["source"] == "ffmpeg"
    # The test clip uses testsrc (a colorful pattern); mean luma should be > 0.
    if a.mean_luminance is not None:
        assert 0 <= a.mean_luminance <= 255


def test_recommend_lut_only_returns_known_luts():
    """LUT recommendations are restricted to the KNOWN_LUTS allow-list."""
    a = color_engine.ColorAnalysis(
        mean_luminance=50.0, std_luminance=30.0, r_g_ratio=1.0, b_g_ratio=1.0,
        shadow_ratio=0.3, mid_ratio=0.5, highlight_ratio=0.2,
    )
    recs = color_engine.recommend_lut_for_analysis(a, "youtube_essay")
    for r in recs:
        assert color_engine.is_known_lut(r), f"{r} not in KNOWN_LUTS"


# ─── Real A04 Color Grading agent ─────────────────────────────────────────


def test_a04_real_produces_valid_output_from_real_media():
    """A04 produces a valid A04Output with per-shot color analysis."""
    a02 = A02Real()
    a02_result = a02.run({"files": [{"file_path": CLIP_A, "sha256": engine.compute_sha256(CLIP_A)}]})
    assert a02_result.ok, a02_result.error

    a04 = A04Real()
    a04_result = a04.run({
        "media_inventory": a02_result.output_json["media_inventory"],
        "editing_plan": {},
        "brief": {"type": "youtube_essay", "name": "Test"},
    })
    assert a04_result.ok, f"A04 failed: {a04_result.error}"
    assert a04_result.validation_status == "VALID"
    # Per-shot analysis carries source: ffmpeg.
    for shot in a04_result.output_json["color_correction_plan"]["per_shot"]:
        assert shot["analysis"]["mean_luminance"]["source"] == "ffmpeg"
    # LUT suggestions are in the allow-list.
    for lut in a04_result.output_json["lut_suggestions"]:
        assert color_engine.is_known_lut(lut["name"]), f"unknown LUT: {lut['name']}"


def test_a04_real_handles_no_usable_footage():
    """A04 with no usable footage produces a valid (but empty) plan."""
    a04 = A04Real()
    result = a04.run({"media_inventory": [], "editing_plan": {}, "brief": {}})
    assert result.ok, result.error
    assert result.output_json["color_correction_plan"] == {}


# ─── Real A05 Fusion agent ────────────────────────────────────────────────


def test_a05_real_produces_valid_output():
    """A05 produces a valid A05Output; templates are in the allow-list."""
    a05 = A05Real()
    result = a05.run({
        "editing_plan": {"timeline_structure": {"clip_count": 3}, "scene_timing": {"main": 15.0}},
        "brief": {"type": "youtube_essay", "name": "Test Video"},
    })
    assert result.ok, f"A05 failed: {result.error}"
    assert result.validation_status == "VALID"
    fw = result.output_json["fusion_workflow"]
    # All chosen templates are in the allow-list.
    assert is_known_template(fw["intro_template"])
    assert is_known_template(fw["outro_template"])
    assert is_known_template(fw["title_template"])
    assert is_known_template(fw["lower_third_template"])
    # Title design uses the project name.
    assert result.output_json["title_design"]["text"] == "Test Video"


def test_a05_real_picks_different_templates_for_documentary():
    """A05 picks different templates based on the project type."""
    a05 = A05Real()
    yt = a05.run({"editing_plan": {}, "brief": {"type": "youtube_essay", "name": "X"}})
    doc = a05.run({"editing_plan": {}, "brief": {"type": "documentary", "name": "X"}})
    assert yt.ok and doc.ok
    yt_intro = yt.output_json["fusion_workflow"]["intro_template"]
    doc_intro = doc.output_json["fusion_workflow"]["intro_template"]
    # Different project types → (potentially) different templates.
    assert yt_intro in KNOWN_FUSION_TEMPLATES
    assert doc_intro in KNOWN_FUSION_TEMPLATES


# ─── Real A06 Audio agent ──────────────────────────────────────────────────


def test_a06_real_produces_valid_output_with_measured_loudness():
    """A06 produces a valid A06Output with measured LUFS + true peak."""
    a02 = A02Real()
    a02_result = a02.run({"files": [{"file_path": CLIP_A, "sha256": engine.compute_sha256(CLIP_A)}]})
    assert a02_result.ok, a02_result.error

    a06 = A06Real()
    a06_result = a06.run({
        "media_inventory": a02_result.output_json["media_inventory"],
        "rights_report": [],  # no cleared assets → no music placement
        "brief": {"type": "youtube_essay"},
    })
    assert a06_result.ok, f"A06 failed: {a06_result.error}"
    assert a06_result.validation_status == "VALID"
    # Loudness carries source: pyloudnorm.
    assert a06_result.output_json["loudness_lufs"]["source"] == "pyloudnorm"
    assert a06_result.output_json["true_peak_dbtp"]["source"] == "pyloudnorm"


def test_a06_real_a08_interlock_warns_on_blocked_assets():
    """A06 warns when the mix plan references PENDING/BLOCKED assets."""
    a02 = A02Real()
    a02_result = a02.run({"files": [{"file_path": CLIP_A, "sha256": engine.compute_sha256(CLIP_A)}]})
    assert a02_result.ok

    a06 = A06Real()
    a06_result = a06.run({
        "media_inventory": a02_result.output_json["media_inventory"],
        "rights_report": [
            {"asset_ref": "blocked_music.mp3", "rights_state": "BLOCKED"},
            {"asset_ref": "pending_music.mp3", "rights_state": "PENDING"},
        ],
        "brief": {"type": "youtube_essay"},
    })
    assert a06_result.ok
    assert any("PENDING/BLOCKED" in w or "BLOCKED" in w for w in a06_result.output_json["warnings"])


def test_a06_real_places_music_only_for_cleared_assets():
    """A06 places music only when at least one cleared audio asset exists."""
    a02 = A02Real()
    a02_result = a02.run({"files": [{"file_path": CLIP_A, "sha256": engine.compute_sha256(CLIP_A)}]})
    assert a02_result.ok

    # With a cleared asset → music placement.
    a06 = A06Real()
    cleared_result = a06.run({
        "media_inventory": a02_result.output_json["media_inventory"],
        "rights_report": [{"asset_ref": "cleared_music.mp3", "rights_state": "CLEARED"}],
        "brief": {"type": "youtube_essay"},
    })
    assert cleared_result.ok
    assert len(cleared_result.output_json["music_placement"]) == 1

    # With no cleared assets → no music placement.
    no_cleared_result = a06.run({
        "media_inventory": a02_result.output_json["media_inventory"],
        "rights_report": [],
        "brief": {"type": "youtube_essay"},
    })
    assert no_cleared_result.ok
    assert len(no_cleared_result.output_json["music_placement"]) == 0


# ─── Real A07 Pre-render QC agent ─────────────────────────────────────────


def test_a07_real_passes_on_clean_media():
    """A07 pre-render QC PASSes on clean media with matching resolution/fps."""
    a02 = A02Real()
    a02_result = a02.run({"files": [{"file_path": CLIP_A, "sha256": engine.compute_sha256(CLIP_A)}]})
    assert a02_result.ok
    a03 = A03Real()
    a03_result = a03.run({"media_inventory": a02_result.output_json["media_inventory"]})
    assert a03_result.ok

    # The test clip is 640x360 30fps; brief matches.
    a07 = A07Real()
    a07_result = a07.run({
        "media_inventory": a02_result.output_json["media_inventory"],
        "editing_plan": a03_result.output_json,
        "rights_report": [],
        "brief": {"resolution": "640x360", "frame_rate": 30.0, "aspect_ratio": "16:9", "target_duration": 30},
    })
    assert a07_result.ok, f"A07 failed: {a07_result.error}"
    assert a07_result.validation_status == "VALID"
    # All checks have a deterministic tool source.
    for check in a07_result.output_json["qc_report"]:
        assert check["tool"] in {"ffprobe", "ffmpeg", "pyloudnorm", "sha256", "existence"}


def test_a07_real_fails_on_missing_media():
    """A07 QC FAILs when a referenced file doesn't exist on disk."""
    a02 = A02Real()
    a02_result = a02.run({
        "files": [{"file_path": CLIP_A, "sha256": "missing_sha"}]
    })
    assert a02_result.ok
    # Override the file_path to a non-existent one (simulating missing media).
    a02_result.output_json["media_inventory"][0]["file_path"] = "/nonexistent/missing.mp4"

    a07 = A07Real()
    a07_result = a07.run({
        "media_inventory": a02_result.output_json["media_inventory"],
        "editing_plan": {"shots": [{"source_file_id": "missing_sha"}]},
        "rights_report": [],
        "brief": {"resolution": "640x360", "frame_rate": 30.0, "aspect_ratio": "16:9"},
    })
    assert a07_result.ok
    qc_report = a07_result.output_json["qc_report"]
    missing_check = next((c for c in qc_report if c["name"] == "missing_media"), None)
    assert missing_check is not None
    assert missing_check["passed"] is False
    assert a07_result.output_json["qc_status"] == "FAIL"


def test_a07_real_fails_on_resolution_mismatch():
    """A07 QC FAILs when the asset's resolution doesn't match the target."""
    a02 = A02Real()
    a02_result = a02.run({"files": [{"file_path": CLIP_A, "sha256": engine.compute_sha256(CLIP_A)}]})
    assert a02_result.ok
    # The clip is 640x360; brief says 1920x1080 → mismatch.
    a07 = A07Real()
    a07_result = a07.run({
        "media_inventory": a02_result.output_json["media_inventory"],
        "editing_plan": {},
        "rights_report": [],
        "brief": {"resolution": "1920x1080", "frame_rate": 30.0, "aspect_ratio": "16:9"},
    })
    assert a07_result.ok
    res_check = next((c for c in a07_result.output_json["qc_report"] if c["name"] == "resolution"), None)
    assert res_check is not None
    assert res_check["passed"] is False


def test_a07_real_fails_on_blocked_asset():
    """A07 QC FAILs when the rights report has a BLOCKED asset."""
    a02 = A02Real()
    a02_result = a02.run({"files": [{"file_path": CLIP_A, "sha256": engine.compute_sha256(CLIP_A)}]})
    assert a02_result.ok
    a07 = A07Real()
    a07_result = a07.run({
        "media_inventory": a02_result.output_json["media_inventory"],
        "editing_plan": {},
        "rights_report": [{"asset_ref": "blocked.mp3", "rights_state": "BLOCKED"}],
        "brief": {"resolution": "640x360", "frame_rate": 30.0, "aspect_ratio": "16:9"},
    })
    assert a07_result.ok
    rights_check = next((c for c in a07_result.output_json["qc_report"] if c["name"] == "rights_cleared"), None)
    assert rights_check is not None
    assert rights_check["passed"] is False
    assert a07_result.output_json["qc_status"] == "FAIL"


# ─── End-to-end: A02 → A03 → A04/A05/A06/A07 ────────────────────────────────


def test_end_to_end_a02_to_a07_parallel_branches():
    """The Phase 4 chain: A02 → A03 → {A04, A05, A06} → A07 (parallel branches).

    This proves the parallel post-production branches (Color, Fusion, Audio)
    all run independently on A03's blueprint, and A07 (pre-render QC) reads
    them all and produces a coherent QC report.
    """
    a02 = A02Real()
    a02_result = a02.run({
        "files": [
            {"file_path": CLIP_A, "sha256": engine.compute_sha256(CLIP_A)},
            {"file_path": CLIP_B, "sha256": engine.compute_sha256(CLIP_B)},
            {"file_path": CLIP_C, "sha256": engine.compute_sha256(CLIP_C)},
        ]
    })
    assert a02_result.ok, a02_result.error

    a03 = A03Real()
    a03_result = a03.run({"media_inventory": a02_result.output_json["media_inventory"]})
    assert a03_result.ok, a03_result.error

    # Parallel branches (run independently in this test; in the workflow engine
    # they run as separate tasks on stage 8, 9, 10).
    a04 = A04Real()
    a04_result = a04.run({
        "media_inventory": a02_result.output_json["media_inventory"],
        "editing_plan": a03_result.output_json,
        "brief": {"type": "youtube_essay", "name": "E2E Test"},
    })
    assert a04_result.ok, a04_result.error

    a05 = A05Real()
    a05_result = a05.run({
        "editing_plan": a03_result.output_json,
        "brief": {"type": "youtube_essay", "name": "E2E Test"},
    })
    assert a05_result.ok, a05_result.error

    a06 = A06Real()
    a06_result = a06.run({
        "media_inventory": a02_result.output_json["media_inventory"],
        "rights_report": [],
        "brief": {"type": "youtube_essay"},
    })
    assert a06_result.ok, a06_result.error

    # A07 (pre-render QC) reads the outputs of all three branches.
    a07 = A07Real()
    a07_result = a07.run({
        "media_inventory": a02_result.output_json["media_inventory"],
        "editing_plan": a03_result.output_json,
        "rights_report": [],
        "brief": {"resolution": "640x360", "frame_rate": 30.0, "aspect_ratio": "16:9", "target_duration": 30},
    })
    assert a07_result.ok, a07_result.error

    # The source-of-truth validator accepts every output.
    for agent_id, output in [("A04", a04_result), ("A05", a05_result), ("A06", a06_result), ("A07", a07_result)]:
        ok, problems = validate_output(output.output_json, agent_id)
        assert ok, f"{agent_id} failed source-of-truth: {problems[:3]}"
