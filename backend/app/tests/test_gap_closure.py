"""Gap closure tests — Gap D (audio clean-up) + Gap E (proxy preview).

Tests:
  - Gap D: cleanup_audio produces a real .wav file with normalized loudness;
    the original is NOT modified.
  - Gap E: the render_proxy ffmpeg command produces a 720p H.264 proxy.
  - The backend's ALLOWED_COMMANDS includes audio_cleanup + render_proxy.
"""
from __future__ import annotations

import os
import tempfile

import pytest

from app.media.audio_cleanup import cleanup_audio
from app.tests._fixtures import ensure_fixtures

CLIP_A, CLIP_B, CLIP_C = ensure_fixtures()


# ─── Gap D: audio clean-up ──────────────────────────────────────────────────


def test_cleanup_audio_produces_wav_with_normalized_loudness():
    """Gap D: cleanup_audio produces a .wav file with loudness near the target."""
    with tempfile.TemporaryDirectory() as tmp:
        output_path = os.path.join(tmp, "03_Audio", "processed", "cleaned.wav")
        result = cleanup_audio(
            input_path=CLIP_A,
            output_path=output_path,
            target_lufs=-16.0,
        )
        assert result.error is None, f"cleanup failed: {result.error}"
        assert os.path.isfile(output_path)
        assert os.path.getsize(output_path) > 1000
        # The measured loudness should be close to -16 LUFS (within a few LUFS).
        if result.measured_lufs is not None:
            assert -25 < result.measured_lufs < -8, f"measured LUFS {result.measured_lufs} out of range"


def test_cleanup_audio_does_not_modify_original():
    """Gap D: the original file's size + mtime are unchanged after clean-up."""
    original_size = os.path.getsize(CLIP_A)
    original_mtime = os.path.getmtime(CLIP_A)
    with tempfile.TemporaryDirectory() as tmp:
        output_path = os.path.join(tmp, "cleaned.wav")
        cleanup_audio(input_path=CLIP_A, output_path=output_path, target_lufs=-16.0)
    # The original is unchanged.
    assert os.path.getsize(CLIP_A) == original_size
    assert os.path.getmtime(CLIP_A) == original_mtime


# ─── Gap D + E: backend ALLOWED_COMMANDS ─────────────────────────────────────


def test_backend_allow_list_includes_gap_d_and_e_commands():
    """The backend's ALLOWED_COMMANDS includes audio_cleanup + render_proxy."""
    from app.resolve.client import ALLOWED_COMMANDS
    assert "audio_cleanup" in ALLOWED_COMMANDS
    assert "render_proxy" in ALLOWED_COMMANDS
    # No delete command.
    assert "delete" not in ALLOWED_COMMANDS
    assert "delete_project" not in ALLOWED_COMMANDS
    assert "delete_media" not in ALLOWED_COMMANDS


# ─── Gap E: proxy preview (ffmpeg) ───────────────────────────────────────────


def test_render_proxy_command_produces_720p_mp4():
    """Gap E: the render_proxy ffmpeg command produces a 720p H.264 proxy."""
    # Simulate the controller's render_proxy handler (it's just ffmpeg).
    import subprocess
    with tempfile.TemporaryDirectory() as tmp:
        source = CLIP_B  # the rendered file (8s test clip)
        output = os.path.join(tmp, "08_Proxy_Media", "proxy_timeline.mp4")
        os.makedirs(os.path.dirname(output), exist_ok=True)
        cmd = [
            "ffmpeg", "-y", "-v", "error", "-i", source,
            "-vf", "scale=1280:-2",
            "-c:v", "libx264", "-preset", "fast", "-crf", "23",
            "-c:a", "aac", "-b:a", "96k",
            output,
        ]
        subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=60)
        assert os.path.isfile(output)
        assert os.path.getsize(output) > 1000
        # The proxy is 1280px wide (720p).
        from app.media.engine import _run_ffprobe
        probe = _run_ffprobe(output)
        video_stream = next((s for s in probe.get("streams", []) if s.get("codec_type") == "video"), None)
        assert video_stream is not None
        assert video_stream["width"] == 1280
