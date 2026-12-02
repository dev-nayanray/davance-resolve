"""Render presets — versioned filenames + per-preset render settings.

The system supports 3 configurable presets:
  - youtube_16x9: 1920x1080, 30fps, H.264, AAC, ~10 Mbps
  - shorts_9x16:  1080x1920, 30fps, H.264, AAC, ~10 Mbps (vertical)
  - master:       1920x1080, 30fps, ProRes 422 HQ (master for archive)

Filenames are versioned: {project-slug}_v{NN}_{preset}.mp4 (or .mov for master).
The version number increments per render of the same preset for the same
project (looked up from the `renders` table).

The render settings dict is passed to the Resolve Controller's
`render_add_job` command (verified on-station). For the dev/test mock
renderer, the same dict is passed to ffmpeg.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, Optional


@dataclass(frozen=True)
class RenderPreset:
    """A render preset (output format + codec + quality)."""

    name: str            # youtube_16x9, shorts_9x16, master
    label: str           # human-readable
    width: int
    height: int
    fps: float
    video_codec: str     # h264, prores
    audio_codec: str     # aac, pcm_s16le
    video_bitrate: Optional[str]   # "10M" for h264; None for prores
    audio_bitrate: str   # "192k"
    container: str       # "mp4", "mov"
    vertical: bool = False


PRESETS: Dict[str, RenderPreset] = {
    "youtube_16x9": RenderPreset(
        name="youtube_16x9",
        label="YouTube 16:9",
        width=1920, height=1080, fps=30.0,
        video_codec="h264", audio_codec="aac",
        video_bitrate="10M", audio_bitrate="192k",
        container="mp4",
    ),
    "shorts_9x16": RenderPreset(
        name="shorts_9x16",
        label="Shorts / Reels 9:16",
        width=1080, height=1920, fps=30.0,
        video_codec="h264", audio_codec="aac",
        video_bitrate="10M", audio_bitrate="192k",
        container="mp4",
        vertical=True,
    ),
    "master": RenderPreset(
        name="master",
        label="Master (ProRes 422 HQ)",
        width=1920, height=1080, fps=30.0,
        video_codec="prores", audio_codec="pcm_s16le",
        video_bitrate=None, audio_bitrate="1536k",
        container="mov",
    ),
}


def get_preset(name: str) -> RenderPreset:
    """Return the preset for the given name. Raises KeyError if unknown."""
    if name not in PRESETS:
        raise KeyError(f"unknown render preset: {name!r} (known: {sorted(PRESETS)})")
    return PRESETS[name]


def make_filename(project_slug: str, version: int, preset_name: str) -> str:
    """Build the versioned filename: {slug}_v{NN}_{preset}.{container}.

    The slug is sanitized (lowercase, alphanumeric + dash). The version is
    zero-padded to 2 digits. The container comes from the preset.
    """
    if not project_slug:
        project_slug = "project"
    slug = re.sub(r"[^a-zA-Z0-9-]+", "-", project_slug.strip().lower()).strip("-") or "project"
    preset = get_preset(preset_name)
    return f"{slug}_v{version:02d}_{preset.name}.{preset.container}"


def render_settings(preset: RenderPreset) -> Dict[str, Any]:
    """Build the render-settings dict for the Resolve Controller.

    The controller passes this to `Project.AddRenderJob(settings)` (verified
    on-station). The dict uses Resolve's documented settings keys.
    For the dev/test mock renderer, the same dict is mapped to ffmpeg args.
    """
    return {
        "MarkIn": 0,
        "MarkOut": 0,  # 0 = render the whole timeline
        "TargetDir": "",  # filled in by the dispatcher
        "CustomName": "",  # filled in by the dispatcher
        "Filename": "",  # full path; filled in by the dispatcher
        "VideoCodec": preset.video_codec,
        "AudioCodec": preset.audio_codec,
        "Width": preset.width,
        "Height": preset.height,
        "FrameRate": preset.fps,
        "VideoBitrate": preset.video_bitrate,
        "AudioBitrate": preset.audio_bitrate,
        "FormatWidth": preset.width,
        "FormatHeight": preset.height,
        "PresetName": preset.name,
    }
