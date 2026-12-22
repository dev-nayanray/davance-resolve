"""OpenTimelineIO exporter — serialize the A03 editing blueprint to .otio.

The new system prompt says: "Prefer timeline import through OTIO or FCPXML
where appropriate." The OTIO format is the industry-standard interchange
format; Resolve 20 supports OTIO import natively (must verify on-station
in Phase 3's Resolve verification sub-task).

This module:
  - Reads an A03 output (the editing blueprint + shots).
  - Builds an OpenTimelineIO Timeline with one video track and one audio
    track, one clip per shot, with source/media references.
  - Writes the .otio file to 07_Resolve_Project/.

The Resolve Controller then imports the .otio into Resolve (verified
on-station). If OTIO import is not supported in the installed version, the
controller falls back to FCPXML or to clip-by-clip `CreateTimelineFromClips`.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

import opentimelineio as otio
from loguru import logger


def export_blueprint_to_otio(
    editing_plan: Dict[str, Any],
    shots: List[Dict[str, Any]],
    output_path: str,
    project_name: str = "Davance Project",
    fps: float = 30.0,
) -> str:
    """Export an A03 editing blueprint to an .otio file.

    Args:
      editing_plan: the A03 output's `editing_blueprint` dict (for metadata).
      shots: the A03 output's `shots` list — each shot has
        `source_file_id` (sha256), `in_point_seconds`, `out_point_seconds`,
        `role`, `shot_id`.
      output_path: full path to the .otio file (in 07_Resolve_Project/).
      project_name: the OTIO timeline name.
      fps: the target frame rate (from the project).

    Returns the output_path on success.

    Each shot becomes a clip on the V1 track with:
      - media_reference: an ExternalReference pointing at the source file
        (the controller will relink to the actual file path on-station).
      - source_range: the in/out points as a TimeRange.
    """
    if not shots:
        logger.warning("export_blueprint_to_otio: no shots; producing an empty timeline")

    timeline = otio.schema.Timeline(name=project_name)
    timeline.metadata["davance_editing_blueprint"] = editing_plan

    # Build the video track (V1).
    video_track = otio.schema.Track(name="V1")
    # Build the audio track (A1) — same clips for Phase 3 (sync sound).
    audio_track = otio.schema.Track(name="A1", kind=otio.schema.TrackKind.Audio)

    rate = float(fps) if fps and fps > 0 else 30.0

    for shot in shots:
        source_path = shot.get("source_file_path") or shot.get("source_file_id", "")
        in_pt = float(shot.get("in_point_seconds", 0.0))
        out_pt = float(shot.get("out_point_seconds", in_pt))
        duration_seconds = max(0.0, out_pt - in_pt)
        if duration_seconds <= 0:
            continue

        # Convert seconds to OTIO RationalTime (frames at the project fps).
        start_frame = int(round(in_pt * rate))
        duration_frames = int(round(duration_seconds * rate))

        media_ref = otio.schema.ExternalReference(
            target_url=source_path,
            available_range=otio.opentime.TimeRange(
                start_time=otio.opentime.RationalTime(start_frame, rate),
                duration=otio.opentime.RationalTime(duration_frames, rate),
            ),
        )
        clip = otio.schema.Clip(
            name=shot.get("shot_id", "clip"),
            media_reference=media_ref,
            source_range=otio.opentime.TimeRange(
                start_time=otio.opentime.RationalTime(start_frame, rate),
                duration=otio.opentime.RationalTime(duration_frames, rate),
            ),
        )
        clip.metadata["davance_role"] = shot.get("role", "A-roll")
        video_track.append(clip)
        # The camera sound of the same file, so Resolve links it instead of leaving it offline.
        audio_track.append(otio.schema.Clip(
            name=clip.name + "_audio",
            media_reference=otio.schema.ExternalReference(
                target_url=source_path, available_range=media_ref.available_range
            ),
            source_range=clip.source_range,
        ))

    timeline.tracks.append(video_track)
    timeline.tracks.append(audio_track)

    # Ensure the output directory exists.
    out_dir = os.path.dirname(output_path)
    if out_dir and not os.path.isdir(out_dir):
        os.makedirs(out_dir, exist_ok=True)

    otio.adapters.write_to_file(timeline, output_path)
    logger.info(f"exported OTIO to {output_path} ({len(shots)} shot(s))")
    return output_path
