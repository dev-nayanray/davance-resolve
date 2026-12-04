"""Fail-closed DaVinci Resolve adapter.

The adapter executes only allow-listed commands and only after a structured
Resolve Studio 20 workstation acceptance report has passed. Mutating Resolve
commands verify exact project (and, where applicable, timeline) identity.
Critical commands require a verified non-empty .drp backup before execution
and a successful project save afterwards.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

from loguru import logger


ALLOWED_COMMANDS = {
    "ping",
    "open_project",
    "create_project",
    "save_project",
    "export_drp",
    "import_media",
    "create_bin",
    "import_otio",
    "create_timeline_from_clips",
    "add_marker",
    "apply_lut",
    "render_add_job",
    "render_start",
    "render_status",
    "render_cancel",
    "close_project",
    "audio_cleanup",
    "render_proxy",
    "validate_template",
    "insert_title",
    "apply_cdl",
}
READ_ONLY_COMMANDS = {"ping", "render_status", "validate_template"}
FILE_COMMANDS = {"audio_cleanup", "render_proxy"}
RESOLVE_MUTATING_COMMANDS = ALLOWED_COMMANDS - READ_ONLY_COMMANDS - FILE_COMMANDS
TIMELINE_COMMANDS = {
    "add_marker",
    "insert_title",
    "apply_cdl",
    "render_add_job",
    "render_start",
    "render_status",
    "render_cancel",
}

REQUIRED_CHECKS = {
    "python_compatibility",
    "resolve_import",
    "resolve_connection",
    "resolve_version",
    "resolve_studio",
    "disposable_project",
    "media_import",
    "otio_timeline_import",
    "marker",
    "project_save",
    "drp_backup",
    "render_queue",
    "render_cancel",
}

REQUIRED_CAPABILITIES: Dict[str, set[str]] = {
    "Resolve": {"GetVersion", "GetProjectManager"},
    "ProjectManager": {"GetCurrentProject", "CreateProject", "OpenProject", "SaveProject"},
    "Project": {
        "GetName",
        "GetMediaPool",
        "GetCurrentTimeline",
        "ExportProject",
        "AddRenderJob",
        "StartRendering",
        "GetRenderJobStatus",
        "StopRendering",
    },
    "MediaPool": {"AddClipsToMediaPool", "CreateTimelineFromClips", "GetRootFolder"},
    "Timeline": {"GetName", "AddMarker", "GetMarkers"},
}


def _major_version(value: Any) -> Optional[int]:
    if isinstance(value, (list, tuple)) and value:
        try:
            return int(value[0])
        except (TypeError, ValueError):
            return None
    match = re.search(r"\b(\d+)(?:\.\d+)?\b", str(value or ""))
    return int(match.group(1)) if match else None


def validate_verified_report(report: Any) -> list[str]:
    """Return validation errors for a workstation acceptance report."""
    errors: list[str] = []
    if not isinstance(report, dict):
        return ["verified report is not a JSON object"]
    if report.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    if report.get("status") != "PASS":
        errors.append("acceptance status must be PASS")
    resolve = report.get("resolve") or {}
    if not isinstance(resolve, dict):
        errors.append("resolve section is missing")
        resolve = {}
    if _major_version(resolve.get("version")) != 20:
        errors.append("Resolve major version must be 20")
    if resolve.get("studio") is not True:
        errors.append("Resolve Studio edition was not verified")
    checks = report.get("checks") or []
    check_status = {}
    if isinstance(checks, list):
        for check in checks:
            if isinstance(check, dict) and check.get("name"):
                check_status[str(check["name"])] = str(check.get("status", "")).upper()
    for name in sorted(REQUIRED_CHECKS):
        if check_status.get(name) != "PASS":
            errors.append(f"required acceptance check {name} did not PASS")
    capabilities = report.get("capabilities") or {}
    objects = report.get("objects") or {}
    for object_name, methods in REQUIRED_CAPABILITIES.items():
        available = set()
        if isinstance(capabilities, dict):
            raw = capabilities.get(object_name) or []
            if isinstance(raw, dict):
                available.update(name for name, present in raw.items() if present)
            elif isinstance(raw, (list, tuple, set)):
                available.update(str(name) for name in raw)
        if isinstance(objects, dict) and isinstance(objects.get(object_name), dict):
            for name, detail in objects[object_name].items():
                if detail is True or (isinstance(detail, dict) and detail.get("present")):
                    available.add(name)
        missing = sorted(methods - available)
        if missing:
            errors.append(f"{object_name} missing required methods: {', '.join(missing)}")
    return errors


@dataclass
class Result:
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
    """Wraps DaVinciResolveScript with identity, backup, and save checks."""

    def __init__(self, verified_json_path: str, archive_folder: str):
        self.verified_path = Path(verified_json_path)
        self.archive_folder = Path(archive_folder)
        self._verified: Dict[str, Any] = {}
        self._verified_errors: list[str] = ["verified report not loaded"]
        self._resolve = None
        self._pm = None
        self._load_verified()

    def _load_verified(self) -> None:
        if not self.verified_path.is_file():
            self._verified_errors = [f"{self.verified_path} not found"]
            logger.warning(f"{self.verified_path} not found — adapter in stub mode")
            return
        try:
            report = json.loads(self.verified_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            self._verified_errors = [f"could not parse verified report: {exc!r}"]
            logger.error(self._verified_errors[0])
            return
        self._verified = report if isinstance(report, dict) else {}
        self._verified_errors = validate_verified_report(report)
        if self._verified_errors:
            logger.error(
                "Resolve acceptance report is not valid: " + "; ".join(self._verified_errors)
            )
        else:
            logger.info("loaded passing Resolve Studio 20 acceptance report")

    @property
    def is_verified(self) -> bool:
        return not self._verified_errors

    @property
    def resolve_version(self) -> Optional[str]:
        resolve = self._verified.get("resolve") or {}
        if isinstance(resolve, dict) and resolve.get("version"):
            return str(resolve["version"])
        return self._verified.get("resolve_version")

    def connect(self) -> bool:
        if not self.is_verified:
            logger.error("cannot connect: Resolve acceptance report has not passed")
            return False
        try:
            import DaVinciResolveScript as dvr

            resolve = dvr.scriptapp("Resolve")
            if resolve is None:
                logger.error("Resolve is not running or no project is open")
                return False
            if not hasattr(resolve, "GetProjectManager"):
                logger.error("Resolve.GetProjectManager is not available")
                return False
            pm = resolve.GetProjectManager()
            if pm is None:
                logger.error("GetProjectManager returned None")
                return False
            version = resolve.GetVersion() if hasattr(resolve, "GetVersion") else None
            if _major_version(version) != 20:
                logger.error(f"Resolve major version is not 20: {version!r}")
                return False
            product = None
            for method in ("GetProductName", "GetProduct"):
                if hasattr(resolve, method):
                    product = getattr(resolve, method)()
                    break
            if not product or "studio" not in str(product).lower():
                logger.error(f"Resolve Studio edition could not be verified: {product!r}")
                return False
            self._resolve = resolve
            self._pm = pm
            logger.info(f"connected to Resolve {version} ({product})")
            return True
        except ImportError as exc:
            logger.error(f"cannot import DaVinciResolveScript: {exc}")
            return False
        except Exception as exc:  # noqa: BLE001
            logger.error(f"connection failed: {exc!r}")
            return False

    def reconnect(self, max_attempts: int = 3, delay: float = 5.0) -> bool:
        self._resolve = None
        self._pm = None
        for attempt in range(1, max_attempts + 1):
            logger.info(f"reconnect attempt {attempt}/{max_attempts}...")
            if self.connect():
                return True
            if attempt < max_attempts:
                time.sleep(delay)
        return False

    def _current_project(self):
        if self._pm is None or not hasattr(self._pm, "GetCurrentProject"):
            return None
        return self._pm.GetCurrentProject()

    @staticmethod
    def _object_name(obj: Any) -> Optional[str]:
        if obj is None or not hasattr(obj, "GetName"):
            return None
        try:
            name = obj.GetName()
        except Exception:
            return None
        return str(name) if name else None

    def verify_project_identity(self, expected_project_name: str) -> bool:
        """Fail closed unless current project name exactly matches."""
        if not expected_project_name:
            return False
        try:
            project = self._current_project()
            actual = self._object_name(project)
            if actual != expected_project_name:
                logger.error(
                    f"project identity mismatch: expected {expected_project_name!r}, got {actual!r}"
                )
                return False
            return True
        except Exception as exc:  # noqa: BLE001
            logger.error(f"project identity verification failed: {exc!r}")
            return False

    def verify_timeline_identity(self, expected_timeline_name: str) -> bool:
        if not expected_timeline_name:
            return False
        try:
            project = self._current_project()
            if project is None or not hasattr(project, "GetCurrentTimeline"):
                return False
            timeline = project.GetCurrentTimeline()
            actual = self._object_name(timeline)
            if actual != expected_timeline_name:
                logger.error(
                    f"timeline identity mismatch: expected {expected_timeline_name!r}, got {actual!r}"
                )
                return False
            return True
        except Exception as exc:  # noqa: BLE001
            logger.error(f"timeline identity verification failed: {exc!r}")
            return False

    def _backup(
        self,
        project_name: str,
        command_id: str,
        archive_folder: Optional[str] = None,
    ) -> Optional[str]:
        """Create and verify a .drp backup; return None on any failure."""
        try:
            project = self._current_project()
            if project is None or not hasattr(project, "ExportProject"):
                return None
            actual_name = self._object_name(project)
            if not actual_name:
                return None
            folder = Path(archive_folder) if archive_folder else self.archive_folder
            folder.mkdir(parents=True, exist_ok=True)
            safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "-", actual_name).strip("-") or "project"
            timestamp = time.strftime("%Y%m%d_%H%M%S")
            drp_path = folder / f"{safe_name}_{timestamp}_{command_id[:8]}.drp"
            if drp_path.exists():
                drp_path = folder / f"{safe_name}_{timestamp}_{command_id}.drp"
            ok = project.ExportProject(str(drp_path), withMedia=False)
            if not ok or not drp_path.is_file() or drp_path.stat().st_size <= 0:
                logger.error(f"backup verification failed: {drp_path}")
                return None
            logger.info(f"backup: {drp_path}")
            return str(drp_path)
        except Exception as exc:  # noqa: BLE001
            logger.error(f"backup failed: {exc!r}")
            return None

    def _save_project(self) -> bool:
        if self._pm is None or not hasattr(self._pm, "SaveProject"):
            return False
        try:
            return bool(self._pm.SaveProject())
        except Exception as exc:  # noqa: BLE001
            logger.error(f"SaveProject failed: {exc!r}")
            return False

    def execute(self, command_id: str, command: str, payload: Dict[str, Any]) -> Result:
        start = time.monotonic()
        payload = payload or {}

        def finish(ok: bool, value: Any = None, error: Optional[str] = None, method: Optional[str] = None) -> Result:
            return Result(
                command_id=command_id,
                ok=ok,
                value=value,
                error=error,
                method=method or command,
                resolve_version=self.resolve_version,
                duration_ms=int((time.monotonic() - start) * 1000),
            )

        if command not in ALLOWED_COMMANDS or command not in _HANDLERS:
            return finish(False, error=f"no handler for command {command!r}")
        if not self.is_verified:
            return finish(
                False,
                error="resolve-api-not-verified: " + "; ".join(self._verified_errors),
            )
        if command not in FILE_COMMANDS and (self._resolve is None or self._pm is None):
            if not self.reconnect(max_attempts=1, delay=0):
                return finish(False, error="resolve-not-connected (reconnect failed; is Resolve running?)")

        expected_project = (
            payload.get("expected_project_name")
            or payload.get("project_name")
            or payload.get("name")
        )
        expected_timeline = payload.get("expected_timeline_name") or payload.get("timeline_name")
        critical = bool(payload.get("critical"))
        backup_path: Optional[str] = None

        if command in RESOLVE_MUTATING_COMMANDS:
            if not expected_project:
                return finish(False, error="expected_project_name is required for mutating Resolve commands")
            if command in {"open_project", "create_project"}:
                # Switching/creating changes identity. Back up the currently
                # open project first when critical; verify target afterwards.
                if critical and self._current_project() is not None:
                    backup_path = self._backup(
                        str(expected_project), command_id, payload.get("archive_folder")
                    )
                    if not backup_path:
                        return finish(False, error="critical .drp backup failed; command not executed")
            else:
                if not self.verify_project_identity(str(expected_project)):
                    return finish(False, error=f"project identity mismatch: expected {expected_project!r}")
                if command in TIMELINE_COMMANDS and expected_timeline:
                    if not self.verify_timeline_identity(str(expected_timeline)):
                        return finish(False, error=f"timeline identity mismatch: expected {expected_timeline!r}")
                if critical:
                    backup_path = self._backup(
                        str(expected_project), command_id, payload.get("archive_folder")
                    )
                    if not backup_path:
                        return finish(False, error="critical .drp backup failed; command not executed")
        elif command == "render_status" and expected_project:
            if not self.verify_project_identity(str(expected_project)):
                return finish(False, error=f"project identity mismatch: expected {expected_project!r}")
            if expected_timeline and not self.verify_timeline_identity(str(expected_timeline)):
                return finish(False, error=f"timeline identity mismatch: expected {expected_timeline!r}")

        handler = _HANDLERS[command]
        try:
            ok, value, error, method = handler(self, payload)
        except Exception as exc:  # noqa: BLE001
            ok, value, error, method = False, None, f"exception: {exc!r}", command

        if ok and command in {"open_project", "create_project"}:
            if not self.verify_project_identity(str(expected_project)):
                ok = False
                error = f"project identity mismatch after {command}: expected {expected_project!r}"
        if ok and command in {"import_otio", "create_timeline_from_clips"} and expected_timeline:
            if not self.verify_timeline_identity(str(expected_timeline)):
                ok = False
                error = f"timeline identity mismatch after {command}: expected {expected_timeline!r}"

        if ok and command in RESOLVE_MUTATING_COMMANDS and command != "close_project":
            if not self._save_project():
                ok = False
                error = "SaveProject failed after command execution"

        if backup_path:
            if isinstance(value, dict):
                value = {**value, "backup_path": backup_path}
            else:
                value = {"result": value, "backup_path": backup_path}
        if isinstance(value, dict):
            value = {
                **value,
                "project_name": self._object_name(self._current_project()) if command not in FILE_COMMANDS else expected_project,
                "resolve_version": self.resolve_version,
            }
            if expected_timeline:
                value.setdefault("timeline_name", expected_timeline)
        return finish(ok, value=value, error=error, method=method)

    def verify_timeline(
        self,
        expected_clip_count: int,
        expected_duration_frames: int = None,
        fps: float = 30.0,
    ) -> Dict[str, Any]:
        errors: list[str] = []
        project = self._current_project()
        if project is None:
            return {"ok": False, "errors": ["no current project"]}
        timeline = project.GetCurrentTimeline() if hasattr(project, "GetCurrentTimeline") else None
        if timeline is None:
            return {"ok": False, "errors": ["no current timeline"]}
        actual_clip_count = 0
        video_track_count = timeline.GetTrackCount("video") if hasattr(timeline, "GetTrackCount") else 0
        for track_idx in range(1, int(video_track_count or 0) + 1):
            if hasattr(timeline, "GetItemListInTrack"):
                items = timeline.GetItemListInTrack("video", track_idx)
                if items:
                    actual_clip_count += len(items)
        actual_duration_frames = int(timeline.GetDuration() or 0) if hasattr(timeline, "GetDuration") else 0
        if actual_clip_count != expected_clip_count:
            errors.append(f"clip count mismatch: expected {expected_clip_count}, got {actual_clip_count}")
        if expected_duration_frames is not None:
            tolerance = max(2, int(expected_duration_frames * 0.01))
            if abs(actual_duration_frames - expected_duration_frames) > tolerance:
                errors.append(
                    f"duration mismatch: expected {expected_duration_frames} frames, got {actual_duration_frames} (tolerance: ±{tolerance})"
                )
        return {
            "ok": not errors,
            "clip_count": actual_clip_count,
            "duration_frames": actual_duration_frames,
            "video_track_count": video_track_count,
            "errors": errors,
        }


def _project(adapter: ResolveAdapter):
    return adapter._current_project()


def _media_pool(adapter: ResolveAdapter):
    project = _project(adapter)
    if project is None or not hasattr(project, "GetMediaPool"):
        return None
    return project.GetMediaPool()


def _timeline(adapter: ResolveAdapter):
    project = _project(adapter)
    if project is None or not hasattr(project, "GetCurrentTimeline"):
        return None
    return project.GetCurrentTimeline()


def _h_ping(adapter: ResolveAdapter, payload: Dict[str, Any]):
    return True, {"pong": True, "verified": True}, None, "ping"


def _h_open_project(adapter: ResolveAdapter, payload: Dict[str, Any]):
    name = payload.get("name") or payload.get("expected_project_name")
    if not name:
        return False, None, "missing 'name'", "ProjectManager.OpenProject"
    pm = adapter._pm
    if pm is None or not hasattr(pm, "OpenProject"):
        return False, None, "ProjectManager.OpenProject not available", "ProjectManager.OpenProject"
    ok = pm.OpenProject(name)
    return bool(ok), {"opened": name}, None if ok else "OpenProject returned False", "ProjectManager.OpenProject"


def _h_create_project(adapter: ResolveAdapter, payload: Dict[str, Any]):
    name = payload.get("name") or payload.get("expected_project_name")
    if not name:
        return False, None, "missing 'name'", "ProjectManager.CreateProject"
    pm = adapter._pm
    if pm is None or not hasattr(pm, "CreateProject"):
        return False, None, "ProjectManager.CreateProject not available", "ProjectManager.CreateProject"
    project = pm.CreateProject(name)
    return project is not None, {"created": name}, None if project else "CreateProject returned None", "ProjectManager.CreateProject"


def _h_save_project(adapter: ResolveAdapter, payload: Dict[str, Any]):
    ok = adapter._save_project()
    return ok, {"saved": ok}, None if ok else "SaveProject failed: returned False", "ProjectManager.SaveProject"


def _h_export_drp(adapter: ResolveAdapter, payload: Dict[str, Any]):
    out_path = payload.get("output_path")
    if not out_path:
        return False, None, "missing 'output_path'", "Project.ExportProject"
    project = _project(adapter)
    if project is None or not hasattr(project, "ExportProject"):
        return False, None, "Project.ExportProject not available", "Project.ExportProject"
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    ok = project.ExportProject(out_path, withMedia=False)
    verified = bool(ok and os.path.isfile(out_path) and os.path.getsize(out_path) > 0)
    return verified, {"exported": out_path, "size": os.path.getsize(out_path) if verified else 0}, None if verified else "ExportProject did not produce a non-empty .drp", "Project.ExportProject"


def _import_media(adapter: ResolveAdapter, files: list[str]):
    mp = _media_pool(adapter)
    if mp is None or not hasattr(mp, "AddClipsToMediaPool"):
        return None, "MediaPool.AddClipsToMediaPool not available"
    result = mp.AddClipsToMediaPool(files)
    if isinstance(result, (list, tuple)):
        return list(result), None if result else "AddClipsToMediaPool returned no clips"
    if result:
        return result, None
    return None, "AddClipsToMediaPool returned falsy"


def _h_import_media(adapter: ResolveAdapter, payload: Dict[str, Any]):
    files = payload.get("files") or []
    if not files:
        return False, None, "missing 'files'", "MediaPool.AddClipsToMediaPool"
    missing = [path for path in files if not os.path.isfile(path)]
    if missing:
        return False, None, f"media files do not exist: {missing[:5]}", "MediaPool.AddClipsToMediaPool"
    clips, error = _import_media(adapter, files)
    count = len(clips) if isinstance(clips, list) else (len(files) if clips else 0)
    return clips is not None and count > 0, {"imported": count, "files": files}, error, "MediaPool.AddClipsToMediaPool"


def _h_create_bin(adapter: ResolveAdapter, payload: Dict[str, Any]):
    name = payload.get("name")
    if not name:
        return False, None, "missing 'name'", "MediaPool.AddSubFolder"
    mp = _media_pool(adapter)
    root = mp.GetRootFolder() if mp is not None and hasattr(mp, "GetRootFolder") else None
    if root is None or not hasattr(root, "AddSubFolder"):
        return False, None, "MediaPool.AddSubFolder not available", "MediaPool.AddSubFolder"
    folder = root.AddSubFolder(name)
    return folder is not None, {"bin": name}, None if folder else "AddSubFolder returned None", "MediaPool.AddSubFolder"


def _h_import_otio(adapter: ResolveAdapter, payload: Dict[str, Any]):
    otio_path = payload.get("otio_path")
    timeline_name = payload.get("timeline_name", "Davance Timeline")
    if not otio_path or not os.path.isfile(otio_path):
        return False, None, "missing or nonexistent 'otio_path'", "Project.ImportOTIO"
    project = _project(adapter)
    if project is None or not hasattr(project, "ImportOTIO"):
        return False, None, "Project.ImportOTIO not available", "Project.ImportOTIO"
    timeline = project.ImportOTIO(otio_path, timeline_name)
    if timeline is None:
        return False, None, "ImportOTIO returned None", "Project.ImportOTIO"
    actual = adapter._object_name(timeline) or adapter._object_name(_timeline(adapter))
    if actual != timeline_name:
        return False, None, f"imported timeline identity mismatch: expected {timeline_name!r}, got {actual!r}", "Project.ImportOTIO"
    return True, {"timeline": timeline_name, "otio_path": otio_path}, None, "Project.ImportOTIO"


def _h_create_timeline_from_clips(adapter: ResolveAdapter, payload: Dict[str, Any]):
    timeline_name = payload.get("timeline_name", "Davance Timeline")
    clip_paths = payload.get("clip_paths") or []
    if not clip_paths:
        return False, None, "missing 'clip_paths'", "MediaPool.CreateTimelineFromClips"
    clips, error = _import_media(adapter, clip_paths)
    if not isinstance(clips, list) or not clips:
        return False, None, error or "clip import did not return clip objects", "MediaPool.CreateTimelineFromClips"
    mp = _media_pool(adapter)
    if mp is None or not hasattr(mp, "CreateTimelineFromClips"):
        return False, None, "MediaPool.CreateTimelineFromClips not available", "MediaPool.CreateTimelineFromClips"
    timeline = mp.CreateTimelineFromClips(timeline_name, clips)
    if timeline is None:
        return False, None, "CreateTimelineFromClips returned None", "MediaPool.CreateTimelineFromClips"
    actual = adapter._object_name(timeline) or adapter._object_name(_timeline(adapter))
    if actual != timeline_name:
        return False, None, f"timeline identity mismatch: expected {timeline_name!r}, got {actual!r}", "MediaPool.CreateTimelineFromClips"
    return True, {"timeline": timeline_name, "clip_count": len(clips)}, None, "MediaPool.CreateTimelineFromClips"


def _h_add_marker(adapter: ResolveAdapter, payload: Dict[str, Any]):
    frame = int(payload.get("frame", 0))
    color = payload.get("color", "Blue")
    name = payload.get("name", "marker")
    note = payload.get("note", "")
    duration = int(payload.get("duration", 1))
    timeline = _timeline(adapter)
    if timeline is None or not hasattr(timeline, "AddMarker"):
        return False, None, "Timeline.AddMarker not available", "Timeline.AddMarker"
    ok = timeline.AddMarker(frame, color, name, note, duration)
    if not ok:
        return False, None, "AddMarker returned False", "Timeline.AddMarker"
    if hasattr(timeline, "GetMarkers"):
        markers = timeline.GetMarkers() or {}
        found = False
        if isinstance(markers, dict):
            for marker_frame, marker in markers.items():
                if int(marker_frame) == frame and isinstance(marker, dict) and marker.get("name") == name:
                    found = True
                    break
        if not found:
            return False, None, "marker read-back verification failed", "Timeline.GetMarkers"
    return True, {"marker": name, "frame": frame}, None, "Timeline.AddMarker"


def _h_apply_lut(adapter: ResolveAdapter, payload: Dict[str, Any]):
    return False, None, "apply_lut is not verified/wired in the controller", "Clip.SetLUT"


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


def _h_validate_template(adapter: ResolveAdapter, payload: Dict[str, Any]):
    template_id = payload.get("template_id")
    if template_id not in _FUSION_TEMPLATE_ALLOW_LIST:
        return False, None, f"template {template_id!r} not in allow-list", "Fusion.ValidateTemplate"
    info = _FUSION_TEMPLATE_ALLOW_LIST[template_id]
    return True, {"template_id": template_id, "type": info["type"], "verified": info["verified"]}, None, "Fusion.ValidateTemplate"


def _h_insert_title(adapter: ResolveAdapter, payload: Dict[str, Any]):
    template_id = payload.get("template_id")
    if template_id not in _FUSION_TEMPLATE_ALLOW_LIST:
        return False, None, f"template {template_id!r} not in allow-list", "Timeline.InsertFusionTitleIntoTimeline"
    timeline = _timeline(adapter)
    if timeline is None or not hasattr(timeline, "InsertFusionTitleIntoTimeline"):
        return False, None, "Timeline.InsertFusionTitleIntoTimeline not available", "Timeline.InsertFusionTitleIntoTimeline"
    result = timeline.InsertFusionTitleIntoTimeline(
        template_id, int(payload.get("start_frame", 0)), payload.get("text_fields", {})
    )
    return bool(result), {"inserted": template_id}, None if result else "InsertFusionTitleIntoTimeline returned falsy", "Timeline.InsertFusionTitleIntoTimeline"


def _h_apply_cdl(adapter: ResolveAdapter, payload: Dict[str, Any]):
    timeline = _timeline(adapter)
    if timeline is None or not hasattr(timeline, "GetItemListInTrack"):
        return False, None, "Timeline.GetItemListInTrack not available", "TimelineItem.SetCDL"
    items = timeline.GetItemListInTrack("video", 1) or []
    clip_index = int(payload.get("clip_index", 0))
    if clip_index < 0 or clip_index >= len(items):
        return False, None, "clip_index out of range", "TimelineItem.SetCDL"
    clip = items[clip_index]
    if not hasattr(clip, "SetCDL"):
        return False, None, "TimelineItem.SetCDL not available", "TimelineItem.SetCDL"
    ok = clip.SetCDL({
        "slope": payload.get("slope", 1.0),
        "offset": payload.get("offset", 0.0),
        "power": payload.get("power", 1.0),
        "saturation": payload.get("saturation", 1.0),
    })
    return bool(ok), {"applied": bool(ok), "clip_index": clip_index}, None if ok else "SetCDL returned False", "TimelineItem.SetCDL"


def _h_render_add_job(adapter: ResolveAdapter, payload: Dict[str, Any]):
    settings = dict(payload.get("settings") or {})
    output_path = payload.get("output_path") or settings.get("OutputPath")
    if output_path:
        settings.setdefault("TargetDir", str(Path(output_path).parent))
        settings.setdefault("CustomName", Path(output_path).stem)
        settings.setdefault("Filename", Path(output_path).name)
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        if os.path.exists(output_path):
            return False, None, f"render output already exists: {output_path}", "Project.AddRenderJob"
    if not settings.get("TargetDir") or not settings.get("CustomName"):
        return False, None, "render settings require TargetDir and CustomName", "Project.AddRenderJob"
    project = _project(adapter)
    if project is None or not hasattr(project, "AddRenderJob"):
        return False, None, "Project.AddRenderJob not available", "Project.AddRenderJob"
    job_id = project.AddRenderJob(settings)
    if job_id in (None, "", False):
        return False, None, "AddRenderJob returned no job ID", "Project.AddRenderJob"
    return True, {"job_id": str(job_id), "output_path": output_path}, None, "Project.AddRenderJob"


def _render_job_ids(project: Any) -> Optional[list[str]]:
    if not hasattr(project, "GetRenderJobList"):
        return None
    try:
        jobs = project.GetRenderJobList() or []
    except Exception:
        return None
    ids: list[str] = []
    for job in jobs:
        if isinstance(job, dict):
            value = job.get("JobId") or job.get("job_id") or job.get("id")
        else:
            value = job
        if value not in (None, ""):
            ids.append(str(value))
    return ids


def _h_render_start(adapter: ResolveAdapter, payload: Dict[str, Any]):
    job_id = payload.get("job_id")
    if not job_id:
        return False, None, "missing 'job_id'", "Project.StartRendering"
    project = _project(adapter)
    if project is None or not hasattr(project, "StartRendering"):
        return False, None, "Project.StartRendering not available", "Project.StartRendering"
    capabilities = adapter._verified.get("capabilities") or {}
    accepts_job_id = bool(capabilities.get("render_start_accepts_job_id"))
    if accepts_job_id:
        ok = project.StartRendering(str(job_id))
    else:
        job_ids = _render_job_ids(project)
        if job_ids != [str(job_id)]:
            return False, None, f"cannot verify render queue contains only job {job_id}: {job_ids}", "Project.StartRendering"
        ok = project.StartRendering()
    return bool(ok), {"started": bool(ok), "job_id": str(job_id)}, None if ok else "StartRendering returned False", "Project.StartRendering"


def _normalize_render_status(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        status = raw.get("JobStatus") or raw.get("status") or raw.get("state") or ""
        progress = raw.get("CompletionPercentage", raw.get("progress_percent", raw.get("progress")))
        error = raw.get("Error") or raw.get("error")
    elif isinstance(raw, bool):
        status = "rendering" if raw else "unknown"
        progress = None
        error = None
    else:
        status = str(raw or "")
        progress = None
        error = None
    normalized = str(status).strip().lower().replace(" ", "_")
    aliases = {
        "complete": "completed",
        "completed": "completed",
        "done": "completed",
        "success": "completed",
        "succeeded": "completed",
        "finished": "completed",
        "rendering": "rendering",
        "in_progress": "rendering",
        "running": "rendering",
        "queued": "queued",
        "pending": "queued",
        "waiting": "queued",
        "failed": "failed",
        "failure": "failed",
        "error": "failed",
        "cancelled": "cancelled",
        "canceled": "cancelled",
        "stopped": "cancelled",
    }
    try:
        progress_value = float(progress) if progress is not None else None
    except (TypeError, ValueError):
        progress_value = None
    return {
        "status": aliases.get(normalized, normalized or "unknown"),
        "progress_percent": progress_value,
        "error": error,
        "raw_status": raw,
    }


def _h_render_status(adapter: ResolveAdapter, payload: Dict[str, Any]):
    job_id = payload.get("job_id")
    if not job_id:
        return False, None, "missing 'job_id'", "Project.GetRenderJobStatus"
    project = _project(adapter)
    if project is None or not hasattr(project, "GetRenderJobStatus"):
        return False, None, "Project.GetRenderJobStatus not available", "Project.GetRenderJobStatus"
    raw = project.GetRenderJobStatus(str(job_id))
    if raw in (None, "", False):
        return False, None, f"render job not found: {job_id}", "Project.GetRenderJobStatus"
    value = _normalize_render_status(raw)
    value["job_id"] = str(job_id)
    return True, value, None, "Project.GetRenderJobStatus"


def _h_render_cancel(adapter: ResolveAdapter, payload: Dict[str, Any]):
    job_id = payload.get("job_id")
    if not job_id:
        return False, None, "missing 'job_id'", "Project.StopRendering"
    project = _project(adapter)
    if project is None or not hasattr(project, "StopRendering"):
        return False, None, "Project.StopRendering not available", "Project.StopRendering"
    ok = project.StopRendering()
    if not ok:
        return False, None, "StopRendering returned False", "Project.StopRendering"
    status_value = None
    if hasattr(project, "GetRenderJobStatus"):
        raw = project.GetRenderJobStatus(str(job_id))
        if raw not in (None, "", False):
            status_value = _normalize_render_status(raw)
    return True, {"cancelled": True, "job_id": str(job_id), "status": status_value}, None, "Project.StopRendering"


def _h_close_project(adapter: ResolveAdapter, payload: Dict[str, Any]):
    pm = adapter._pm
    if pm is None or not hasattr(pm, "CloseProject"):
        return False, None, "ProjectManager.CloseProject not available", "ProjectManager.CloseProject"
    ok = pm.CloseProject()
    return bool(ok), {"closed": bool(ok)}, None if ok else "CloseProject returned False", "ProjectManager.CloseProject"


def _run_file_command(cmd: list[str], output_path: str, method: str):
    if os.path.exists(output_path):
        return False, None, f"refusing to overwrite existing output: {output_path}", method
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=300)
    except Exception as exc:  # noqa: BLE001
        return False, None, f"{method} exception: {exc!r}", method
    if not os.path.isfile(output_path) or os.path.getsize(output_path) <= 0:
        return False, None, f"{method} did not produce a non-empty output", method
    return True, {"output_path": output_path, "size": os.path.getsize(output_path)}, None, method


def _h_audio_cleanup(adapter: ResolveAdapter, payload: Dict[str, Any]):
    input_path = payload.get("input_path")
    output_path = payload.get("output_path")
    if not input_path or not output_path or not os.path.isfile(input_path):
        return False, None, "missing or nonexistent input_path/output_path", "ffmpeg.audio_cleanup"
    if os.path.realpath(input_path) == os.path.realpath(output_path):
        return False, None, "audio cleanup must not overwrite the original", "ffmpeg.audio_cleanup"
    target_lufs = float(payload.get("target_lufs", -16.0))
    true_peak = float(payload.get("true_peak", -1.5))
    cmd = [
        "ffmpeg", "-n", "-v", "error", "-i", input_path,
        "-af", f"afftdn=nf=-25,loudnorm=I={target_lufs}:TP={true_peak}:LRA=11",
        "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", output_path,
    ]
    return _run_file_command(cmd, output_path, "ffmpeg.audio_cleanup")


def _h_render_proxy(adapter: ResolveAdapter, payload: Dict[str, Any]):
    source_path = payload.get("source_path")
    output_path = payload.get("output_path")
    if not source_path or not output_path or not os.path.isfile(source_path):
        return False, None, "missing or nonexistent source_path/output_path", "ffmpeg.render_proxy"
    if os.path.realpath(source_path) == os.path.realpath(output_path):
        return False, None, "proxy render must not overwrite the source", "ffmpeg.render_proxy"
    cmd = [
        "ffmpeg", "-n", "-v", "error", "-i", source_path,
        "-vf", "scale=1280:-2", "-c:v", "libx264", "-preset", "fast", "-crf", "23",
        "-c:a", "aac", "-b:a", "96k", output_path,
    ]
    return _run_file_command(cmd, output_path, "ffmpeg.render_proxy")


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
    "validate_template": _h_validate_template,
    "insert_title": _h_insert_title,
    "apply_cdl": _h_apply_cdl,
    "render_add_job": _h_render_add_job,
    "render_start": _h_render_start,
    "render_status": _h_render_status,
    "render_cancel": _h_render_cancel,
    "close_project": _h_close_project,
    "audio_cleanup": _h_audio_cleanup,
    "render_proxy": _h_render_proxy,
}
