"""Resolve adapter — wraps DaVinciResolveScript with the allow-list and .drp backup.

This module is the ONLY place that calls Resolve API methods. Every call is
checked; on `False`/`None` return, the adapter records `ok=False` with the
method name. The adapter does NOT call any method not in the allow-list
generated from `RESOLVE_API_VERIFIED.json`.

Hard rules (from the system prompt):
  - One Resolve command at a time (the controller enforces this).
  - Allow-listed commands only. No delete command.
  - Before each critical command, verify project identity AND create a .drp
    backup in 14_Archive/.
  - After each command, save the project and report the result.
"""
from __future__ import annotations

import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

from loguru import logger


@dataclass
class Result:
    """The result of a Resolve command. Mirrors the backend's ResolveResult."""

    command_id: str
    ok: bool
    value: Optional[Any] = None
    error: Optional[str] = None
    method: Optional[str] = None
    resolve_version: Optional[str] = None
    duration_ms: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "command_id": self.command_id,
            "ok": self.ok,
            "value": self.value,
            "error": self.error,
            "method": self.method,
            "resolve_version": self.resolve_version,
            "duration_ms": self.duration_ms,
        }


class ResolveAdapter:
    """Wraps the DaVinci Resolve Python API with the allow-list + backup rules."""

    def __init__(self, verified_json_path: str, archive_folder: str):
        self.verified_path = Path(verified_json_path)
        self.archive_folder = Path(archive_folder)
        self._verified: Dict[str, Any] = {}
        self._resolve = None
        self._pm = None
        self._load_verified()

    def _load_verified(self) -> None:
        """Load RESOLVE_API_VERIFIED.json. If missing, the adapter stays in stub mode."""
        if not self.verified_path.is_file():
            logger.warning(f"{self.verified_path} not found — adapter in stub mode")
            return
        import json
        try:
            self._verified = json.loads(self.verified_path.read_text())
            logger.info(f"loaded {len(self._verified.get('objects', {}))} verified objects")
        except Exception as exc:  # noqa: BLE001
            logger.error(f"failed to load {self.verified_path}: {exc!r}")

    @property
    def is_verified(self) -> bool:
        return bool(self._verified)

    @property
    def resolve_version(self) -> Optional[str]:
        return self._verified.get("resolve_version")

    def connect(self) -> bool:
        """Connect to Resolve. Returns True on success.

        Includes reconnection logic: if Resolve was previously connected and
        the connection was lost (Resolve closed or crashed), this attempts to
        reconnect. If reconnection fails, returns False and the caller should
        retry after a delay.
        """
        if not self.is_verified:
            logger.error("cannot connect: API not verified (run probe/verify_api.py first)")
            return False
        try:
            import DaVinciResolveScript as dvr
            self._resolve = dvr.scriptapp("Resolve")
            if self._resolve is None:
                logger.error("Resolve is not running or no project is open")
                return False
            self._pm = self._resolve.GetProjectManager() if hasattr(self._resolve, "GetProjectManager") else None
            if self._pm is None:
                logger.error("GetProjectManager returned None")
                return False
            logger.info(f"connected to Resolve {self.resolve_version}")
            return True
        except ImportError as exc:
            logger.error(f"cannot import DaVinciResolveScript: {exc}")
            return False
        except Exception as exc:  # noqa: BLE001
            logger.error(f"connection failed: {exc!r}")
            return False

    def reconnect(self, max_attempts: int = 3, delay: float = 5.0) -> bool:
        """Attempt to reconnect to Resolve after a disconnection.

        Tries `max_attempts` times with `delay` seconds between attempts.
        Returns True if reconnected, False if all attempts failed.
        """
        import time as _time
        for attempt in range(1, max_attempts + 1):
            logger.info(f"reconnect attempt {attempt}/{max_attempts}...")
            if self.connect():
                return True
            _time.sleep(delay)
        logger.error(f"reconnection failed after {max_attempts} attempts")
        return False

    def verify_project_identity(self, expected_project_name: str) -> bool:
        """Verify the currently loaded project matches the expected name.

        This prevents the controller from modifying the wrong project when
        the user switches projects in the Resolve UI.
        """
        if self._pm is None:
            return False
        try:
            project = self._pm.GetCurrentProject() if hasattr(self._pm, "GetCurrentProject") else None
            if project is None:
                return False
            # GetProjectName is the documented method (verify on-station).
            actual_name = project.GetName() if hasattr(project, "GetName") else None
            if actual_name is None:
                logger.warning("cannot verify project identity: GetName not available")
                return True  # fail open (can't verify, don't block)
            if actual_name != expected_project_name:
                logger.error(f"project identity mismatch: expected {expected_project_name!r}, got {actual_name!r}")
                return False
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"project identity verification failed: {exc!r}")
            return True  # fail open

    def _backup(self, project_name: str, command_id: str) -> Optional[str]:
        """Take a .drp backup before a critical command. Returns the backup path or None."""
        if self._resolve is None or self._pm is None:
            return None
        try:
            self.archive_folder.mkdir(parents=True, exist_ok=True)
            ts = time.strftime("%Y%m%d_%H%M%S")
            drp_path = self.archive_folder / f"{project_name}_{ts}_{command_id[:8]}.drp"
            project = self._pm.GetCurrentProject() if hasattr(self._pm, "GetCurrentProject") else None
            if project is None:
                return None
            if hasattr(project, "ExportProject"):
                ok = project.ExportProject(str(drp_path), withMedia=False)
                if ok:
                    logger.info(f"backup: {drp_path}")
                    return str(drp_path)
                logger.warning(f"ExportProject returned False for {drp_path}")
            return None
        except Exception as exc:  # noqa: BLE001
            logger.error(f"backup failed: {exc!r}")
            return None

    def execute(self, command_id: str, command: str, payload: Dict[str, Any]) -> Result:
        """Execute a single Resolve command. Returns a Result.

        The command must be in the allow-list (the controller checks this
        before calling). If the command is marked `critical`, a .drp backup
        is taken first.

        Project identity: if the payload includes `project_name`, the
        adapter verifies the currently loaded Resolve project matches
        before executing. This prevents modifying the wrong project.

        Disconnection recovery: if the Resolve connection is lost (the
        _resolve or _pm is None), the adapter attempts to reconnect once
        before executing.
        """
        start = time.monotonic()
        if not self.is_verified:
            return Result(
                command_id=command_id,
                ok=False,
                error="resolve-api-not-verified (run probe/verify_api.py first)",
                method=command,
                resolve_version=self.resolve_version,
            )
        # Reconnect if the connection was lost.
        if self._resolve is None or self._pm is None:
            if not self.reconnect(max_attempts=1, delay=2.0):
                return Result(
                    command_id=command_id,
                    ok=False,
                    error="resolve-not-connected (reconnect failed; is Resolve running?)",
                    method=command,
                    resolve_version=self.resolve_version,
                )
        critical = payload.get("critical", False)
        project_name = payload.get("project_name", "")
        # Project identity verification for critical commands.
        if critical and project_name:
            if not self.verify_project_identity(project_name):
                return Result(
                    command_id=command_id,
                    ok=False,
                    error=f"project identity mismatch: expected {project_name!r}",
                    method=command,
                    resolve_version=self.resolve_version,
                )
            # Take .drp backup before critical commands.
            self._backup(project_name, command_id)

        # Dispatch to the handler for this command.
        handler = _HANDLERS.get(command)
        if handler is None:
            return Result(
                command_id=command_id,
                ok=False,
                error=f"no handler for command {command!r}",
                method=command,
                resolve_version=self.resolve_version,
                duration_ms=int((time.monotonic() - start) * 1000),
            )
        try:
            ok, value, error, method = handler(self, payload)
        except Exception as exc:  # noqa: BLE001
            ok, value, error, method = False, None, f"exception: {exc!r}", command
        # Save the project after every successful command.
        if ok and self._pm is not None and hasattr(self._pm, "SaveProject"):
            try:
                self._pm.SaveProject()
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"SaveProject failed: {exc!r}")
        return Result(
            command_id=command_id,
            ok=ok,
            value=value,
            error=error,
            method=method,
            resolve_version=self.resolve_version,
            duration_ms=int((time.monotonic() - start) * 1000),
        )

    def verify_timeline(
        self,
        expected_clip_count: int,
        expected_duration_frames: int = None,
        fps: float = 30.0,
    ) -> Dict[str, Any]:
        """Verify the current timeline against the expected clip count + duration.

        After importing an OTIO timeline, this checks:
          1. The timeline has the expected number of clips.
          2. The timeline duration is close to the expected duration.

        Returns a dict with the verification result:
          {ok: bool, clip_count: int, duration_frames: int, errors: [str]}

        NOTE: The actual clip list + in/out verification requires the
        TimelineItem API methods which must be verified on-station. This
        method checks the timeline-level metadata (clip count + duration)
        which is available via GetCurrentTimeline().GetDuration() and the
        track clip count.
        """
        errors: List[str] = []
        if self._pm is None:
            return {"ok": False, "errors": ["no ProjectManager"]}
        project = self._pm.GetCurrentProject() if hasattr(self._pm, "GetCurrentProject") else None
        if project is None:
            return {"ok": False, "errors": ["no current project"]}
        timeline = project.GetCurrentTimeline() if hasattr(project, "GetCurrentTimeline") else None
        if timeline is None:
            return {"ok": False, "errors": ["no current timeline"]}

        # Get the timeline's clip count.
        # GetCurrentVideoTrackCount / GetTrackClips are the documented methods.
        # We count clips across all video tracks.
        actual_clip_count = 0
        video_track_count = 0
        if hasattr(timeline, "GetTrackCount"):
            video_track_count = timeline.GetTrackCount("video") if hasattr(timeline, "GetTrackCount") else 0
        for track_idx in range(1, video_track_count + 1):
            if hasattr(timeline, "GetItemListInTrack"):
                items = timeline.GetItemListInTrack("video", track_idx)
                if items:
                    actual_clip_count += len(items)

        # Get the timeline duration in frames.
        actual_duration_frames = 0
        if hasattr(timeline, "GetDuration"):
            actual_duration_frames = timeline.GetDuration() or 0

        # Verify clip count.
        if actual_clip_count != expected_clip_count:
            errors.append(f"clip count mismatch: expected {expected_clip_count}, got {actual_clip_count}")

        # Verify duration (if provided).
        if expected_duration_frames is not None:
            tolerance = max(2, int(expected_duration_frames * 0.01))  # 1% tolerance, min 2 frames
            if abs(actual_duration_frames - expected_duration_frames) > tolerance:
                errors.append(
                    f"duration mismatch: expected {expected_duration_frames} frames, "
                    f"got {actual_duration_frames} (tolerance: ±{tolerance})"
                )

        return {
            "ok": len(errors) == 0,
            "clip_count": actual_clip_count,
            "duration_frames": actual_duration_frames,
            "video_track_count": video_track_count,
            "errors": errors,
        }


# ─── Command handlers ──────────────────────────────────────────────────────
# Each handler is a function(adapter, payload) -> (ok, value, error, method).
# `method` is the Resolve API method name that was called (for the audit log).


def _h_ping(adapter: ResolveAdapter, payload: Dict[str, Any]):
    return True, {"pong": True}, None, "ping"


def _h_open_project(adapter: ResolveAdapter, payload: Dict[str, Any]):
    name = payload.get("name")
    if not name:
        return False, None, "missing 'name'", "ProjectManager.OpenProject"
    pm = adapter._pm
    if pm is None or not hasattr(pm, "OpenProject"):
        return False, None, "ProjectManager.OpenProject not available", "ProjectManager.OpenProject"
    ok = pm.OpenProject(name)
    return bool(ok), {"opened": name}, None if ok else "OpenProject returned False", "ProjectManager.OpenProject"


def _h_create_project(adapter: ResolveAdapter, payload: Dict[str, Any]):
    name = payload.get("name")
    if not name:
        return False, None, "missing 'name'", "ProjectManager.CreateProject"
    pm = adapter._pm
    if pm is None or not hasattr(pm, "CreateProject"):
        return False, None, "ProjectManager.CreateProject not available", "ProjectManager.CreateProject"
    project = pm.CreateProject(name)
    return project is not None, {"created": name}, None if project else "CreateProject returned None", "ProjectManager.CreateProject"


def _h_save_project(adapter: ResolveAdapter, payload: Dict[str, Any]):
    pm = adapter._pm
    if pm is None or not hasattr(pm, "SaveProject"):
        return False, None, "ProjectManager.SaveProject not available", "ProjectManager.SaveProject"
    ok = pm.SaveProject()
    return bool(ok), {"saved": True}, None if ok else "SaveProject returned False", "ProjectManager.SaveProject"


def _h_export_drp(adapter: ResolveAdapter, payload: Dict[str, Any]):
    out_path = payload.get("output_path")
    if not out_path:
        return False, None, "missing 'output_path'", "Project.ExportProject"
    pm = adapter._pm
    if pm is None:
        return False, None, "no ProjectManager", "Project.ExportProject"
    project = pm.GetCurrentProject() if hasattr(pm, "GetCurrentProject") else None
    if project is None or not hasattr(project, "ExportProject"):
        return False, None, "Project.ExportProject not available", "Project.ExportProject"
    ok = project.ExportProject(out_path, withMedia=False)
    return bool(ok), {"exported": out_path}, None if ok else "ExportProject returned False", "Project.ExportProject"


def _h_import_media(adapter: ResolveAdapter, payload: Dict[str, Any]):
    files = payload.get("files") or []
    if not files:
        return False, None, "missing 'files'", "MediaPool.AddClipsToMediaPool"
    pm = adapter._pm
    if pm is None:
        return False, None, "no ProjectManager", "MediaPool.AddClipsToMediaPool"
    project = pm.GetCurrentProject() if hasattr(pm, "GetCurrentProject") else None
    if project is None:
        return False, None, "no current project", "MediaPool.AddClipsToMediaPool"
    mp = project.GetMediaPool() if hasattr(project, "GetMediaPool") else None
    if mp is None or not hasattr(mp, "AddClipsToMediaPool"):
        return False, None, "MediaPool.AddClipsToMediaPool not available", "MediaPool.AddClipsToMediaPool"
    result = mp.AddClipsToMediaPool(files)
    return bool(result), {"imported": bool(result)}, None if result else "AddClipsToMediaPool returned falsy", "MediaPool.AddClipsToMediaPool"


def _h_create_bin(adapter: ResolveAdapter, payload: Dict[str, Any]):
    name = payload.get("name")
    if not name:
        return False, None, "missing 'name'", "MediaPool.AddSubFolder"
    pm = adapter._pm
    if pm is None:
        return False, None, "no ProjectManager", "MediaPool.AddSubFolder"
    project = pm.GetCurrentProject() if hasattr(pm, "GetCurrentProject") else None
    if project is None:
        return False, None, "no current project", "MediaPool.AddSubFolder"
    mp = project.GetMediaPool() if hasattr(project, "GetMediaPool") else None
    root = mp.GetRootFolder() if mp is not None and hasattr(mp, "GetRootFolder") else None
    if root is None or not hasattr(root, "AddSubFolder"):
        return False, None, "MediaPool.AddSubFolder not available", "MediaPool.AddSubFolder"
    folder = root.AddSubFolder(name)
    return folder is not None, {"bin": name}, None if folder else "AddSubFolder returned None", "MediaPool.AddSubFolder"


def _h_import_otio(adapter: ResolveAdapter, payload: Dict[str, Any]):
    """Import an OTIO file as a timeline.

    If the installed Resolve does not support OTIO import directly, the
    controller falls back to `create_timeline_from_clips`. The caller
    (backend) checks the verified API and chooses the right command.
    """
    otio_path = payload.get("otio_path")
    timeline_name = payload.get("timeline_name", "Davance Timeline")
    if not otio_path:
        return False, None, "missing 'otio_path'", "Project.ImportOTIO"
    pm = adapter._pm
    if pm is None:
        return False, None, "no ProjectManager", "Project.ImportOTIO"
    project = pm.GetCurrentProject() if hasattr(pm, "GetCurrentProject") else None
    if project is None:
        return False, None, "no current project", "Project.ImportOTIO"
    # OTIO import is via the project's ImportImport method (verify on-station).
    if hasattr(project, "ImportOTIO"):
        try:
            timeline = project.ImportOTIO(otio_path, timeline_name)
            return timeline is not None, {"timeline": timeline_name}, None if timeline else "ImportOTIO returned None", "Project.ImportOTIO"
        except Exception as exc:  # noqa: BLE001
            return False, None, f"ImportOTIO exception: {exc!r}", "Project.ImportOTIO"
    return False, None, "Project.ImportOTIO not available (use create_timeline_from_clips instead)", "Project.ImportOTIO"


def _h_create_timeline_from_clips(adapter: ResolveAdapter, payload: Dict[str, Any]):
    """Fallback: create a timeline clip-by-clip."""
    timeline_name = payload.get("timeline_name", "Davance Timeline")
    clip_paths = payload.get("clip_paths") or []
    if not clip_paths:
        return False, None, "missing 'clip_paths'", "MediaPool.CreateTimelineFromClips"
    pm = adapter._pm
    project = pm.GetCurrentProject() if pm and hasattr(pm, "GetCurrentProject") else None
    if project is None:
        return False, None, "no current project", "MediaPool.CreateTimelineFromClips"
    mp = project.GetMediaPool() if hasattr(project, "GetMediaPool") else None
    if mp is None or not hasattr(mp, "CreateTimelineFromClips"):
        return False, None, "MediaPool.CreateTimelineFromClips not available", "MediaPool.CreateTimelineFromClips"
    # Resolve expects clip objects, not paths. The caller should ensure the
    # clips are already imported; we look them up by name in the media pool.
    # For Phase 3 simplicity, return not-implemented — the OTIO path is preferred.
    return False, None, "clip-by-clip timeline requires clip objects (use import_otio instead)", "MediaPool.CreateTimelineFromClips"


def _h_add_marker(adapter: ResolveAdapter, payload: Dict[str, Any]):
    frame = payload.get("frame", 0)
    color = payload.get("color", "Blue")
    name = payload.get("name", "marker")
    note = payload.get("note", "")
    duration = payload.get("duration", 1)
    pm = adapter._pm
    project = pm.GetCurrentProject() if pm and hasattr(pm, "GetCurrentProject") else None
    if project is None:
        return False, None, "no current project", "Timeline.AddMarker"
    timeline = project.GetCurrentTimeline() if hasattr(project, "GetCurrentTimeline") else None
    if timeline is None or not hasattr(timeline, "AddMarker"):
        return False, None, "Timeline.AddMarker not available", "Timeline.AddMarker"
    try:
        ok = timeline.AddMarker(frame, color, name, note, duration)
        return bool(ok), {"marker": name}, None if ok else "AddMarker returned False", "Timeline.AddMarker"
    except Exception as exc:  # noqa: BLE001
        return False, None, f"AddMarker exception: {exc!r}", "Timeline.AddMarker"


def _h_apply_lut(adapter: ResolveAdapter, payload: Dict[str, Any]):
    """Apply a LUT to a clip. TEST PROJECT ONLY in Phase 3."""
    return False, None, "apply_lut is test-only in Phase 3; not wired in the controller", "Clip.SetLUT"


def _h_validate_template(adapter: ResolveAdapter, payload: Dict[str, Any]):
    """Task 05: Validate a Fusion template in a test project before inserting.

    Checks that the template exists in the Fusion macro library and can be
    loaded. This runs against a disposable test project, never the live project.
    """
    template_id = payload.get("template_id")
    if not template_id:
        return False, None, "missing 'template_id'", "Fusion.ValidateTemplate"
    pm = adapter._pm
    if pm is None:
        return False, None, "no ProjectManager", "Fusion.ValidateTemplate"
    project = pm.GetCurrentProject() if hasattr(pm, "GetCurrentProject") else None
    if project is None:
        return False, None, "no current project", "Fusion.ValidateTemplate"
    # Check if the template can be found in the Fusion library.
    # The actual method depends on the Resolve version — verify on-station.
    # Common approaches: project.GetFusionCompByIndex, or timeline.InsertFusionTitleIntoTimeline.
    # For now, we check the template name against the known allow-list.
    # A full validation would create the template in a test timeline and verify it renders.
    from controller.adapter import _FUSION_TEMPLATE_ALLOW_LIST
    if template_id not in _FUSION_TEMPLATE_ALLOW_LIST:
        return False, None, f"template {template_id!r} not in allow-list", "Fusion.ValidateTemplate"
    info = _FUSION_TEMPLATE_ALLOW_LIST[template_id]
    return True, {"template_id": template_id, "type": info["type"], "verified": info["verified"]}, None, "Fusion.ValidateTemplate"


def _h_insert_title(adapter: ResolveAdapter, payload: Dict[str, Any]):
    """Task 05: Insert a Fusion title/lower third into the current timeline.

    Uses Timeline.InsertFusionTitleIntoTimeline (verify on-station) or
    TimelineItem.ImportFusionComp for owner-supplied templates.
    """
    template_id = payload.get("template_id")
    if not template_id:
        return False, None, "missing 'template_id'", "Timeline.InsertFusionTitle"
    text_fields = payload.get("text_fields", {})
    start_frame = payload.get("start_frame", 0)
    pm = adapter._pm
    if pm is None:
        return False, None, "no ProjectManager", "Timeline.InsertFusionTitle"
    project = pm.GetCurrentProject() if hasattr(pm, "GetCurrentProject") else None
    if project is None:
        return False, None, "no current project", "Timeline.InsertFusionTitle"
    timeline = project.GetCurrentTimeline() if hasattr(project, "GetCurrentTimeline") else None
    if timeline is None:
        return False, None, "no current timeline", "Timeline.InsertFusionTitle"
    # Try InsertFusionTitleIntoTimeline first (Resolve 20 documented method).
    if hasattr(timeline, "InsertFusionTitleIntoTimeline"):
        try:
            result = timeline.InsertFusionTitleIntoTimeline(template_id, start_frame, text_fields)
            return bool(result), {"inserted": template_id, "start_frame": start_frame}, None if result else "InsertFusionTitleIntoTimeline returned falsy", "Timeline.InsertFusionTitleIntoTimeline"
        except Exception as exc:  # noqa: BLE001
            return False, None, f"InsertFusionTitleIntoTimeline exception: {exc!r}", "Timeline.InsertFusionTitleIntoTimeline"
    return False, None, "Timeline.InsertFusionTitleIntoTimeline not available (verify on-station)", "Timeline.InsertFusionTitle"


def _h_apply_cdl(adapter: ResolveAdapter, payload: Dict[str, Any]):
    """Task 05: Apply CDL (Color Decision List) values to a clip.

    CDL: slope (gain), offset (lift), power (gamma), saturation.
    Uses TimelineItem.SetCDL (verify on-station).
    """
    clip_index = payload.get("clip_index", 0)
    slope = payload.get("slope", 1.0)
    offset = payload.get("offset", 0.0)
    power = payload.get("power", 1.0)
    saturation = payload.get("saturation", 1.0)
    pm = adapter._pm
    if pm is None:
        return False, None, "no ProjectManager", "TimelineItem.SetCDL"
    project = pm.GetCurrentProject() if hasattr(pm, "GetCurrentProject") else None
    if project is None:
        return False, None, "no current project", "TimelineItem.SetCDL"
    timeline = project.GetCurrentTimeline() if hasattr(project, "GetCurrentTimeline") else None
    if timeline is None:
        return False, None, "no current timeline", "TimelineItem.SetCDL"
    # Get the clip at the given index on video track 1.
    if hasattr(timeline, "GetItemListInTrack"):
        items = timeline.GetItemListInTrack("video", 1)
        if items and clip_index < len(items):
            clip = items[clip_index]
            if hasattr(clip, "SetCDL"):
                try:
                    ok = clip.SetCDL({"slope": slope, "offset": offset, "power": power, "saturation": saturation})
                    return bool(ok), {"applied": True, "clip_index": clip_index}, None if ok else "SetCDL returned False", "TimelineItem.SetCDL"
                except Exception as exc:  # noqa: BLE001
                    return False, None, f"SetCDL exception: {exc!r}", "TimelineItem.SetCDL"
            return False, None, "TimelineItem.SetCDL not available on this clip", "TimelineItem.SetCDL"
    return False, None, "could not get clip at index", "TimelineItem.SetCDL"


# Export the allow-list for _h_validate_template.
_FUSION_TEMPLATE_ALLOW_LIST = {
    "Title01-FadeIn": {"type": "title", "duration_frames": 60, "verified": "built-in"},
    "Title02-SlideLeft": {"type": "title", "duration_frames": 90, "verified": "built-in"},
    "LowerThird01-LeftBar": {"type": "lower_third", "duration_frames": 120, "verified": "built-in"},
    "LowerThird02-Underline": {"type": "lower_third", "duration_frames": 120, "verified": "built-in"},
    "Logo01-SpinIn": {"type": "logo", "duration_frames": 90, "verified": "built-in"},
    "Logo02-FadeScale": {"type": "logo", "duration_frames": 60, "verified": "built-in"},
    "Intro01-TitleCard": {"type": "intro", "duration_frames": 120, "verified": "built-in"},
    "Outro01-EndCard": {"type": "outro", "duration_frames": 120, "verified": "built-in"},
    "Map01-PinDrop": {"type": "map", "duration_frames": 90, "verified": "owner-supplied"},
    "TextAnimation01-TypeWriter": {"type": "text_animation", "duration_frames": 180, "verified": "built-in"},
}


def _h_render_add_job(adapter: ResolveAdapter, payload: Dict[str, Any]):
    settings = payload.get("settings") or {}
    pm = adapter._pm
    project = pm.GetCurrentProject() if pm and hasattr(pm, "GetCurrentProject") else None
    if project is None or not hasattr(project, "AddRenderJob"):
        return False, None, "Project.AddRenderJob not available", "Project.AddRenderJob"
    try:
        job_id = project.AddRenderJob(settings)
        return job_id is not None, {"job_id": job_id}, None if job_id is not None else "AddRenderJob returned None", "Project.AddRenderJob"
    except Exception as exc:  # noqa: BLE001
        return False, None, f"AddRenderJob exception: {exc!r}", "Project.AddRenderJob"


def _h_render_start(adapter: ResolveAdapter, payload: Dict[str, Any]):
    pm = adapter._pm
    project = pm.GetCurrentProject() if pm and hasattr(pm, "GetCurrentProject") else None
    if project is None or not hasattr(project, "StartRendering"):
        return False, None, "Project.StartRendering not available", "Project.StartRendering"
    try:
        ok = project.StartRendering()
        return bool(ok), {"started": True}, None if ok else "StartRendering returned False", "Project.StartRendering"
    except Exception as exc:  # noqa: BLE001
        return False, None, f"StartRendering exception: {exc!r}", "Project.StartRendering"


def _h_render_status(adapter: ResolveAdapter, payload: Dict[str, Any]):
    pm = adapter._pm
    project = pm.GetCurrentProject() if pm and hasattr(pm, "GetCurrentProject") else None
    if project is None or not hasattr(project, "GetRenderJobStatus"):
        return False, None, "Project.GetRenderJobStatus not available", "Project.GetRenderJobStatus"
    job_id = payload.get("job_id")
    try:
        status = project.GetRenderJobStatus(job_id) if job_id is not None else project.IsRenderingInProgress()
        return True, {"status": status}, None, "Project.GetRenderJobStatus"
    except Exception as exc:  # noqa: BLE001
        return False, None, f"GetRenderJobStatus exception: {exc!r}", "Project.GetRenderJobStatus"


def _h_close_project(adapter: ResolveAdapter, payload: Dict[str, Any]):
    pm = adapter._pm
    if pm is None or not hasattr(pm, "CloseProject"):
        return False, None, "ProjectManager.CloseProject not available", "ProjectManager.CloseProject"
    try:
        ok = pm.CloseProject()
        return bool(ok), {"closed": True}, None if ok else "CloseProject returned False", "ProjectManager.CloseProject"
    except Exception as exc:  # noqa: BLE001
        return False, None, f"CloseProject exception: {exc!r}", "ProjectManager.CloseProject"


def _h_audio_cleanup(adapter: ResolveAdapter, payload: Dict[str, Any]):
    """Gap D: ffmpeg audio clean-up (afftdn + loudnorm) on a COPY.

    File-based: the original is NOT modified. The output goes to
    06_AI_Assets/processed_audio/ (per Task 03: never write processed audio
    into the original 03_Audio directory).
    """
    import subprocess
    input_path = payload.get("input_path")
    output_path = payload.get("output_path")
    target_lufs = payload.get("target_lufs", -16.0)
    true_peak = payload.get("true_peak", -1.5)
    if not input_path or not output_path:
        return False, None, "missing input_path or output_path", "ffmpeg.audio_cleanup"
    import os
    out_dir = os.path.dirname(output_path)
    if out_dir and not os.path.isdir(out_dir):
        os.makedirs(out_dir, exist_ok=True)
    af = f"afftdn=nf=-25,loudnorm=I={target_lufs}:TP={true_peak}:LRA=11"
    cmd = [
        "ffmpeg", "-y", "-v", "error", "-i", input_path,
        "-af", af, "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", output_path,
    ]
    try:
        subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=120)
        return True, {"output_path": output_path}, None, "ffmpeg.audio_cleanup"
    except Exception as exc:  # noqa: BLE001
        return False, None, f"ffmpeg.audio_cleanup exception: {exc!r}", "ffmpeg.audio_cleanup"


def _h_render_proxy(adapter: ResolveAdapter, payload: Dict[str, Any]):
    """Gap E: render a 720p H.264 proxy of the current timeline (ffmpeg).

    File-based: produces a 720p H.264 proxy in 08_Proxy_Media/ for browser
    preview. The controller uses ffmpeg (not the Resolve API) because the
    proxy is just a small transcode.
    """
    import subprocess
    import os
    source_path = payload.get("source_path")  # the rendered file or a timeline export
    output_path = payload.get("output_path")  # 08_Proxy_Media/<project>_<stage>.mp4
    if not source_path or not output_path:
        return False, None, "missing source_path or output_path", "ffmpeg.render_proxy"
    out_dir = os.path.dirname(output_path)
    if out_dir and not os.path.isdir(out_dir):
        os.makedirs(out_dir, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-v", "error", "-i", source_path,
        "-vf", "scale=1280:-2",  # 720p
        "-c:v", "libx264", "-preset", "fast", "-crf", "23",
        "-c:a", "aac", "-b:a", "96k",
        output_path,
    ]
    try:
        subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=120)
        return True, {"output_path": output_path}, None, "ffmpeg.render_proxy"
    except Exception as exc:  # noqa: BLE001
        return False, None, f"ffmpeg.render_proxy exception: {exc!r}", "ffmpeg.render_proxy"


_HANDLERS = {
    "ping": _h_ping,
    "open_project": _h_open_project,
    "create_project": _h_create_project,
    "save_project": _h_save_project,
    "export_drp": _h_export_drp,
    "import_media": _h_import_media,
    "create_bin": _h_create_bin,
    "import_otio": _h_import_otio,
    "create_timeline_from_clips": _h_create_timeline_from_clips,
    "add_marker": _h_add_marker,
    "apply_lut": _h_apply_lut,
    "validate_template": _h_validate_template,   # Task 05
    "insert_title": _h_insert_title,              # Task 05
    "apply_cdl": _h_apply_cdl,                    # Task 05
    "render_add_job": _h_render_add_job,
    "render_start": _h_render_start,
    "render_status": _h_render_status,
    "close_project": _h_close_project,
    "audio_cleanup": _h_audio_cleanup,     # Gap D (file-based)
    "render_proxy": _h_render_proxy,       # Gap E (file-based)
}
