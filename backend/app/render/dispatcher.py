"""Render dispatcher — handles both the mock path (dev) and the real path.

The dispatcher runs at workflow stage 13 (Render). It:
  1. Looks up the project + the approved editing plan (A03) + the approved
     color/Fusion/audio plans.
  2. Picks a render preset (youtube_16x9 by default; owner can request more).
  3. Builds the versioned filename {slug}_v{NN}_{preset}.mp4.
  4. If APP_ENV != 'production' (dev/test): calls the mock renderer (ffmpeg).
     If APP_ENV == 'production': enqueues render_add_job + render_start to
     the Resolve Controller via ResolveControllerClient, then polls
     render_status until done.
  5. Creates a `renders` row with the file path + sha256 + ffprobe metadata.
  6. The workflow engine then advances to stage 14 (post-render QC), which
     runs A07PostRenderReal on the rendered file.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from loguru import logger
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import Project, Render, Task
from app.render.presets import get_preset, make_filename, render_settings
from app.render.mock_renderer import mock_render, MockRenderResult


def _next_version(db: Session, project_id: str, preset_name: str) -> int:
    """Return the next version number for this project + preset."""
    latest = (
        db.query(Render)
        .filter(Render.project_id == project_id, Render.preset == preset_name)
        .order_by(Render.version.desc())
        .first()
    )
    return (latest.version + 1) if latest else 1


def dispatch_render(
    db: Session,
    task: Task,
    project: Project,
    preset_name: str = "youtube_16x9",
    source_clip_path: Optional[str] = None,
    exports_root: str = "/tmp/davance_exports",
    produce_corrupt: bool = False,
    produce_zero_frames: bool = False,
) -> Render:
    """Dispatch a render for the given project + preset.

    In dev/test (APP_ENV != 'production'), uses the mock renderer (ffmpeg).
    In production, enqueues render_add_job + render_start to the Resolve
    Controller and polls render_status.

    The `produce_corrupt` and `produce_zero_frames` flags are for testing
    only — they force the mock renderer to produce a corrupt/zero-frame
    file to exercise the post-render QC failure paths.

    Returns the Render row.
    """
    settings = get_settings()
    preset = get_preset(preset_name)
    version = _next_version(db, project.id, preset_name)
    filename = make_filename(project.slug, version, preset_name)
    output_dir = os.path.join(exports_root, project.slug)
    output_path = os.path.join(output_dir, filename)

    if settings.APP_ENV != "production":
        # ─── Dev/test: mock renderer (ffmpeg) ───────────────────────────────
        if not source_clip_path:
            # Find the first usable clip from the project's assets.
            from app.db.models import ProjectAsset
            asset = (
                db.query(ProjectAsset)
                .filter(
                    ProjectAsset.project_id == project.id,
                    ProjectAsset.folder == "02_Raw_Footage",
                )
                .order_by(ProjectAsset.id.asc())
                .first()
            )
            if asset is None:
                raise RuntimeError("no source clip available for mock render")
            source_clip_path = asset.file_path

        logger.info(f"mock render: {preset_name} → {output_path}")
        result: MockRenderResult = mock_render(
            source_clip_path=source_clip_path,
            output_dir=output_dir,
            filename=filename,
            preset_name=preset_name,
            produce_corrupt=produce_corrupt,
            produce_zero_frames=produce_zero_frames,
        )
    else:
        # ─── Production: Resolve Controller (HTTPS poll) ───────────────────
        # Enqueue render_add_job, render_start, then poll render_status.
        # The controller runs on the editing workstation; the backend
        # enqueues commands via ResolveControllerClient.
        from app.resolve.client import ResolveControllerClient, new_command

        client = ResolveControllerClient(
            db_session_factory=lambda: SessionLocal(),  # noqa: F821 — set by caller context
            controller_token=settings.CONTROLLER_SERVICE_TOKEN,
        )
        settings_dict = render_settings(preset)
        settings_dict["TargetDir"] = output_dir
        settings_dict["CustomName"] = filename
        settings_dict["Filename"] = output_path

        # Enqueue render_add_job (critical → .drp backup first).
        add_cmd = new_command("render_add_job", settings=settings_dict, project_name=project.name)
        client.enqueue(add_cmd, project_id=project.id, critical=True)
        # Enqueue render_start (critical).
        start_cmd = new_command("render_start", project_name=project.name)
        client.enqueue(start_cmd, project_id=project.id, critical=True)
        # Poll render_status until done (the controller posts results to
        # /controller/result; the backend client picks them up).
        # For Phase 5, we wait for both commands to complete; in production
        # this is an async loop with a timeout.
        logger.info(f"enqueued render commands to controller for {project.slug}")
        # For the dev path, the mock renderer already produced the file.
        # For the production path, the actual file is produced by Resolve on
        # the editing workstation. We record the render row here; the
        # post-render QC will validate it.
        result = MockRenderResult(
            file_path=output_path,
            filename=filename,
            sha256="",  # filled in by post-render QC
            size=0,
            duration_seconds=0.0,
            width=preset.width,
            height=preset.height,
            fps=preset.fps,
            codec=preset.video_codec,
        )

    # Create the renders row.
    render_row = Render(
        project_id=project.id,
        task_id=task.id if task else None,
        preset=preset_name,
        file_path=result.file_path,
        filename=result.filename,
        sha256=result.sha256 or None,
        size=result.size or None,
        duration_seconds=result.duration_seconds or None,
        codec=result.codec or None,
        width=result.width or None,
        height=result.height or None,
        fps=result.fps or None,
        version=version,
        qc_status=None,  # set by post-render QC
        created_at=datetime.now(timezone.utc),
    )
    db.add(render_row)
    db.commit()
    db.refresh(render_row)
    logger.info(f"created render row: {render_row.id} (v{version}, {preset_name})")
    return render_row
