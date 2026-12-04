"""Mock renderer — produces a real rendered file with ffmpeg for dev/test.

The real renderer runs on the editing workstation via the Resolve Controller
(`render_add_job` + `render_start` + `render_status`). On the dev sandbox
(no Resolve), this mock renderer produces an actual .mp4/.mov file using
ffmpeg so the post-render QC has a real file to validate.

The mock renderer is triggered by setting `LLM_PROVIDER=mock` (or any dev
env) — the dispatcher checks `APP_ENV != 'production'` and uses the mock
renderer instead of enqueuing a command to the controller.

The mock renderer:
  1. Takes the first usable clip from the media inventory as the source.
  2. Transcodes it to the preset's resolution + codec + container.
  3. Writes the file to `09_Exports/<project-slug>/<filename>`.
  4. Returns the file path + the FFprobe metadata for the renders table.

For the zero-frame HEVC test, the mock renderer can be told to produce a
"corrupt" render (a 1-frame all-black file) to exercise the post-render QC
zero-frame detection.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from loguru import logger

from app.render.presets import RenderPreset, get_preset


@dataclass
class MockRenderResult:
    """The result of a mock render."""

    file_path: str
    filename: str
    sha256: str
    size: int
    duration_seconds: float
    width: int
    height: int
    fps: float
    codec: str
    error: Optional[str] = None


def _ffprobe_rendered(file_path: str) -> Dict[str, Any]:
    """Run ffprobe on the rendered file and return parsed metadata."""
    from app.media.engine import _run_ffprobe
    return _run_ffprobe(file_path)


def mock_render(
    source_clip_path: str,
    output_dir: str,
    filename: str,
    preset_name: str,
    produce_corrupt: bool = False,
    produce_zero_frames: bool = False,
) -> MockRenderResult:
    """Render a file with ffmpeg (dev/test path).

    Args:
      source_clip_path: the source clip to transcode (from the media inventory).
      output_dir: the 09_Exports/<project-slug>/ directory.
      filename: the versioned filename ({slug}_v{NN}_{preset}.mp4).
      preset_name: youtube_16x9 / shorts_9x16 / master.
      produce_corrupt: if True, write a non-video file (to test corrupt-file QC).
      produce_zero_frames: if True, produce a 1-frame all-black file
        (to test zero-frame detection — simulates the publicly-reported
        AddRenderJob HEVC bug).

    Returns a MockRenderResult. Raises RuntimeError on ffmpeg failure.
    """
    preset = get_preset(preset_name)
    os.makedirs(output_dir, exist_ok=True)
    output_path = os.path.join(output_dir, filename)
    if os.path.exists(output_path):
        raise FileExistsError(f"refusing to overwrite existing render output: {output_path}")

    if produce_corrupt:
        # Write a non-video file (just bytes) to simulate a corrupt render.
        with open(output_path, "xb") as f:
            f.write(b"not a real video file")
        return MockRenderResult(
            file_path=output_path, filename=filename, sha256="", size=0,
            duration_seconds=0.0, width=0, height=0, fps=0.0, codec="",
            error="corrupt render (intentional)",
        )

    if produce_zero_frames:
        # Produce a 1-frame all-black file at the preset's resolution.
        # This simulates the AddRenderJob zero-frame HEVC bug.
        cmd = [
            "ffmpeg", "-n", "-v", "error",
            "-f", "lavfi", "-i", f"color=black:s={preset.width}x{preset.height}:r={preset.fps}:d=1",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration=1",
            "-frames:v", "1",
            "-c:v", "libx264", "-preset", "ultrafast",
            "-c:a", "aac",
            output_path,
        ]
        subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=60)
    else:
        # Normal mock render: transcode the source clip to the preset's format.
        vf = f"scale={preset.width}:{preset.height}:force_original_aspect_ratio=decrease,pad={preset.width}:{preset.height}:(ow-iw)/2:(oh-ih)/2"
        if preset.video_codec == "h264":
            vcodec_args = ["-c:v", "libx264", "-preset", "ultrafast", "-b:v", preset.video_bitrate or "10M"]
        elif preset.video_codec == "prores":
            vcodec_args = ["-c:v", "prores_ks", "-profile:v", "3"]  # ProRes 422 HQ
        else:
            vcodec_args = ["-c:v", "libx264", "-preset", "ultrafast"]

        # Simulate the approved audio mix loudness target. Without this,
        # a quiet source clip produces a technically valid mock export that
        # correctly fails post-render loudness QC.
        loudness_target = -23.0 if preset.name == "master" else -14.0
        audio_filter_args = []
        try:
            from app.media.audio import measure_loudness

            measured = measure_loudness(source_clip_path)
            if measured.lufs is not None:
                gain_db = loudness_target - measured.lufs
                if measured.true_peak_dbtp is not None:
                    gain_db = min(gain_db, -1.5 - measured.true_peak_dbtp)
                gain_db = max(-12.0, min(12.0, gain_db))
                if abs(gain_db) > 0.1:
                    audio_filter_args = ["-af", f"volume={gain_db:.2f}dB"]
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"mock render loudness measurement failed: {exc!r}")
        if preset.audio_codec == "aac":
            acodec_args = [*audio_filter_args, "-c:a", "aac", "-b:a", preset.audio_bitrate]
        else:
            acodec_args = [*audio_filter_args, "-c:a", preset.audio_codec]

        cmd = [
            "ffmpeg", "-n", "-v", "error",
            "-i", source_clip_path,
            "-vf", vf,
            "-r", str(preset.fps),
            *vcodec_args,
            *acodec_args,
            "-movflags", "+faststart" if preset.container == "mp4" else "-f", preset.container,
            output_path,
        ]
        # The "-movflags +faststart" / "-f mov" placement is tricky; simplify.
        cmd = [
            "ffmpeg", "-n", "-v", "error",
            "-i", source_clip_path,
            "-vf", vf,
            "-r", str(preset.fps),
            *vcodec_args,
            *acodec_args,
            output_path,
        ]
        subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=120)

    # Probe the rendered file.
    try:
        probe = _ffprobe_rendered(output_path)
    except Exception as exc:  # noqa: BLE001
        return MockRenderResult(
            file_path=output_path, filename=filename, sha256="", size=0,
            duration_seconds=0.0, width=0, height=0, fps=0.0, codec="",
            error=f"ffprobe failed: {exc!r}",
        )

    fmt = probe.get("format", {})
    streams = probe.get("streams", [])
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    duration = float(fmt.get("duration", 0.0)) if fmt.get("duration") else 0.0

    # SHA-256 + size.
    import hashlib
    h = hashlib.sha256()
    size = 0
    with open(output_path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
            size += len(chunk)
    sha = h.hexdigest()

    width = int(video_stream.get("width", 0)) if video_stream else 0
    height = int(video_stream.get("height", 0)) if video_stream else 0
    fps = 0.0
    if video_stream:
        fr_str = video_stream.get("r_frame_rate", "0/1")
        try:
            num, den = fr_str.split("/")
            fps = float(num) / float(den) if float(den) != 0 else 0.0
        except (ValueError, ZeroDivisionError):
            fps = 0.0
    codec = video_stream.get("codec_name", "") if video_stream else ""

    return MockRenderResult(
        file_path=output_path,
        filename=filename,
        sha256=sha,
        size=size,
        duration_seconds=duration,
        width=width,
        height=height,
        fps=fps,
        codec=codec,
    )
