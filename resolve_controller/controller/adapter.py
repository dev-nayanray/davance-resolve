"""Fail-closed DaVinci Resolve adapter.

Every Resolve call here is one named in Resolve's published scripting README
(Developer/Scripting/README.txt). The adapter runs a command only when:

- the workstation probe (probe/verify_api.py) has passed on this machine,
- the running Resolve is the exact version the probe passed on,
- the feature the command needs passed in the probe (the capability matrix).

Mutating commands verify the open project's (and timeline's) exact name.
Critical commands first write a .drp backup with ProjectManager.ExportProject
and check it is not empty; every mutating command saves the project after.
There is no delete or publish command.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from loguru import logger

from controller.paths import PathMap, PathMapError, localize_comp, localize_otio

REPORT_SCHEMA_VERSION = 2
MIN_MAJOR_VERSION = 20

ALLOWED_COMMANDS = {
    "ping",
    "open_project",
    "create_project",
    "save_project",
    "export_drp",
    "import_media",
    "create_bin",
    "import_otio",
    "open_timeline",
    "create_timeline_from_clips",
    "add_marker",
    "add_markers",
    "apply_lut",
    "apply_cdl",
    "apply_grade",
    "insert_title",
    "place_audio",
    "place_graphics",
    "place_mix",
    "render_add_job",
    "render_start",
    "render_status",
    "render_cancel",
    "close_project",
    "audio_cleanup",
    "render_proxy",
    "validate_template",
    # Photo page (Resolve 21.2 Photo API). No delete commands.
    "photo_album",
    "photo_apply",
    "photo_preview",
    "photo_export",
    "photo_export_status",
}
READ_ONLY_COMMANDS = {"ping", "render_status", "validate_template", "photo_preview", "photo_export_status"}
FILE_COMMANDS = {"audio_cleanup", "render_proxy"}
RESOLVE_MUTATING_COMMANDS = ALLOWED_COMMANDS - READ_ONLY_COMMANDS - FILE_COMMANDS
TIMELINE_COMMANDS = {
    "add_marker", "add_markers", "apply_lut", "apply_cdl", "apply_grade", "insert_title", "place_audio",
    "place_graphics", "place_mix", "render_add_job", "render_start", "render_status", "render_cancel",
}

# Checks that must pass before the controller runs anything.
REQUIRED_CHECKS = {
    "python_compatibility",
    "resolve_import",
    "resolve_connection",
    "resolve_version",
    "resolve_studio",
    "disposable_project",
    "project_settings",
    "media_import",
    "otio_timeline_import",
    "marker",
    "project_save",
    "drp_backup",
    "render_queue",
    "render_cancel",
}
# Features that may fail on a given Resolve; a command needing one that did not
# pass is refused and the owner is told what to do by hand.
OPTIONAL_FEATURES = {"cdl", "lut", "fusion_title", "audio_placement", "photo"}
COMMAND_FEATURES = {
    "apply_cdl": {"cdl"},
    "apply_lut": {"lut"},
    "insert_title": {"fusion_title"},
    "place_audio": {"audio_placement"},
    "place_mix": {"audio_placement"},
    "photo_album": {"photo"},
    "photo_apply": {"photo"},
    "photo_preview": {"photo"},
    "photo_export": {"photo"},
    "photo_export_status": {"photo"},
}
MANUAL_STEPS = {
    "cdl": "Color page: for each clip, set the primary wheels from the approved colour plan "
           "(slope = Gain, offset = Lift, power = Gamma, saturation = Sat).",
    "lut": "Color page: right-click the clip's first node, choose LUT, and pick the conversion LUT named "
           "in the colour plan.",
    "fusion_title": "Edit page: Effects > Titles > Fusion Titles, drag 'Text+' to the start of the timeline on a "
                    "track above the picture, and type the project name in the Inspector.",
    "audio_placement": "Edit page: import the cleaned WAV files from 03_Audio/processed, place each one under its "
                       "clip on a new audio track at the same position, then switch off track A1.",
    "photo": "Photo page: import the photos into an album, set each photo's primaries from the edit plan "
             "(slope = Gain, offset = Lift, power = Gamma, saturation = Sat), its look and crop, and export the "
             "album with the settings on the Photos page.",
}


def _version_fields(value: Any) -> Optional[List[int]]:
    if isinstance(value, (list, tuple)) and value:
        try:
            return [int(v) for v in list(value)[:3]]
        except (TypeError, ValueError):
            return None
    match = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", str(value or ""))
    if not match:
        return None
    return [int(match.group(1)), int(match.group(2)), int(match.group(3) or 0)]


def version_text(fields: Optional[List[int]]) -> str:
    return ".".join(str(f) for f in fields) if fields else "unknown"


def validate_verified_report(report: Any) -> List[str]:
    """Return the reasons a workstation acceptance report cannot be used (empty when it can)."""
    errors: List[str] = []
    if not isinstance(report, dict):
        return ["verified report is not a JSON object"]
    if report.get("schema_version") != REPORT_SCHEMA_VERSION:
        errors.append(f"report format {report.get('schema_version')!r} is not {REPORT_SCHEMA_VERSION}; run the probe again")
    if report.get("status") != "PASS":
        errors.append("acceptance status must be PASS")
    resolve = report.get("resolve") if isinstance(report.get("resolve"), dict) else {}
    fields = _version_fields(resolve.get("version_fields") or resolve.get("version"))
    if not fields:
        errors.append("the Resolve version was not recorded")
    elif fields[0] < MIN_MAJOR_VERSION:
        errors.append(f"Resolve {version_text(fields)} is older than {MIN_MAJOR_VERSION}")
    if resolve.get("studio") is not True:
        errors.append("Resolve Studio edition was not verified")
    status = {
        str(c.get("name")): str(c.get("status", "")).upper()
        for c in report.get("checks") or [] if isinstance(c, dict) and c.get("name")
    }
    for name in sorted(REQUIRED_CHECKS):
        if status.get(name) != "PASS":
            errors.append(f"required check {name} did not PASS")
    return errors


def feature_status(report: Dict[str, Any]) -> Dict[str, str]:
    features = report.get("features") if isinstance(report.get("features"), dict) else {}
    return {name: str((features.get(name) or {}).get("status", "NOT_TESTED")).upper() for name in sorted(OPTIONAL_FEATURES)}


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


class Unsupported(Exception):
    """The command needs a feature that did not pass the probe on this Resolve."""


class ResolveAdapter:
    """Wraps DaVinciResolveScript with version, capability, identity, backup and save checks."""

    def __init__(self, verified_json_path: str, archive_folder: str, path_map: Optional[PathMap] = None):
        self.verified_path = Path(verified_json_path)
        self.archive_folder = Path(archive_folder)
        self.paths = path_map or PathMap([])
        self._verified: Dict[str, Any] = {}
        self._verified_errors: List[str] = ["verified report not loaded"]
        self._resolve = None
        self._pm = None
        self.running_version: Optional[List[int]] = None
        self.edition: Optional[str] = None
        self.connect_error: Optional[str] = None
        self._load_verified()

    # ── verification ───────────────────────────────────────────────────
    def _load_verified(self) -> None:
        if not self.verified_path.is_file():
            self._verified_errors = [f"{self.verified_path} not found; run the probe on this workstation"]
            logger.warning(self._verified_errors[0])
            return
        try:
            report = json.loads(self.verified_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            self._verified_errors = [f"could not read the probe report: {exc!r}"]
            logger.error(self._verified_errors[0])
            return
        self._verified = report if isinstance(report, dict) else {}
        self._verified_errors = validate_verified_report(report)
        if self._verified_errors:
            logger.error("probe report cannot be used: " + "; ".join(self._verified_errors))
        else:
            logger.info(f"probe report accepted for Resolve {version_text(self.verified_version)}")

    @property
    def is_verified(self) -> bool:
        return not self._verified_errors

    @property
    def verified_version(self) -> Optional[List[int]]:
        resolve = self._verified.get("resolve") if isinstance(self._verified.get("resolve"), dict) else {}
        return _version_fields(resolve.get("version_fields") or resolve.get("version"))

    @property
    def resolve_version(self) -> Optional[str]:
        fields = self.running_version or self.verified_version
        return version_text(fields) if fields else None

    @property
    def features(self) -> Dict[str, str]:
        return feature_status(self._verified)

    def status_summary(self) -> Dict[str, Any]:
        """What the dashboard may show about this workstation."""
        return {
            "verified": self.is_verified,
            "problems": list(self._verified_errors) + (
                [self.connect_error] if self.is_verified and self.connect_error and self._resolve is None else []),
            "verified_version": version_text(self.verified_version) if self.verified_version else None,
            "running_version": version_text(self.running_version) if self.running_version else None,
            "edition": self.edition or (self._verified.get("resolve") or {}).get("edition"),
            "connected": self._resolve is not None,
            "probe_generated_at": self._verified.get("generated_at"),
            "checks": {str(c.get("name")): str(c.get("status")) for c in self._verified.get("checks") or []
                       if isinstance(c, dict)},
            "features": self.features,
            "path_map": bool(self.paths.pairs),
        }

    # ── connection ─────────────────────────────────────────────────────
    def _connect_failed(self, reason: str) -> bool:
        self.connect_error = reason
        logger.error(reason)
        return False

    def connect(self) -> bool:
        if not self.is_verified:
            return self._connect_failed("cannot connect: the probe report has not passed")
        try:
            import DaVinciResolveScript as dvr

            resolve = dvr.scriptapp("Resolve")
            if resolve is None:
                return self._connect_failed("Resolve is not running, or external scripting is switched off in its preferences")
            version = _version_fields(resolve.GetVersion())
            if not version:
                return self._connect_failed("Resolve did not report its version")
            if version != self.verified_version:
                self.running_version = version
                return self._connect_failed(
                    f"Resolve {version_text(version)} is running but the probe passed on "
                    f"{version_text(self.verified_version)}; run the probe again after a Resolve update"
                )
            product = resolve.GetProductName()
            if not product or "studio" not in str(product).lower():
                return self._connect_failed(f"Resolve Studio edition could not be verified: {product!r}")
            pm = resolve.GetProjectManager()
            if pm is None:
                return self._connect_failed("GetProjectManager returned None")
            self._resolve, self._pm = resolve, pm
            self.running_version, self.edition = version, str(product)
            self.connect_error = None
            if "STAND-IN" in str(product):
                logger.warning("connected to the test stand-in, NOT to DaVinci Resolve")
            logger.info(f"connected to {product} {version_text(version)}")
            return True
        except ImportError as exc:
            return self._connect_failed(f"cannot import DaVinciResolveScript: {exc}")
        except Exception as exc:  # noqa: BLE001
            return self._connect_failed(f"connection failed: {exc!r}")

    def _alive(self) -> bool:
        """Resolve's objects return None once Resolve has quit; ask for the version to find out."""
        if self._resolve is None:
            return False
        try:
            return bool(self._resolve.GetVersion())
        except Exception:  # noqa: BLE001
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

    # ── identity, backup, save ─────────────────────────────────────────
    def _current_project(self):
        if self._pm is None:
            return None
        try:
            return self._pm.GetCurrentProject()
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def _object_name(obj: Any) -> Optional[str]:
        if obj is None:
            return None
        try:
            name = obj.GetName()
        except Exception:  # noqa: BLE001
            return None
        return str(name) if name else None

    def verify_project_identity(self, expected_project_name: str) -> bool:
        if not expected_project_name:
            return False
        actual = self._object_name(self._current_project())
        if actual != expected_project_name:
            logger.error(f"project identity mismatch: expected {expected_project_name!r}, got {actual!r}")
            return False
        return True

    def verify_timeline_identity(self, expected_timeline_name: str) -> bool:
        if not expected_timeline_name:
            return False
        project = self._current_project()
        actual = self._object_name(project.GetCurrentTimeline()) if project is not None else None
        if actual != expected_timeline_name:
            logger.error(f"timeline identity mismatch: expected {expected_timeline_name!r}, got {actual!r}")
            return False
        return True

    def _backup(self, command_id: str, archive_folder: Optional[str] = None) -> Optional[str]:
        """Export the open project to a new .drp and check it is not empty; None on any failure."""
        try:
            name = self._object_name(self._current_project())
            if not name or self._pm is None:
                return None
            folder = Path(archive_folder) if archive_folder else self.archive_folder
            folder.mkdir(parents=True, exist_ok=True)
            safe = re.sub(r"[^A-Za-z0-9_.-]+", "-", name).strip("-") or "project"
            path = folder / f"{safe}_{time.strftime('%Y%m%d_%H%M%S')}_{command_id[:8]}.drp"
            if path.exists():
                path = folder / f"{safe}_{time.strftime('%Y%m%d_%H%M%S')}_{command_id}.drp"
            ok = self._pm.ExportProject(name, str(path), True)
            if not ok or not path.is_file() or path.stat().st_size <= 0:
                logger.error(f"backup check failed: {path}")
                return None
            logger.info(f"backup: {path}")
            return str(path)
        except Exception as exc:  # noqa: BLE001
            logger.error(f"backup failed: {exc!r}")
            return None

    def _save_project(self) -> bool:
        if self._pm is None:
            return False
        try:
            return bool(self._pm.SaveProject())
        except Exception as exc:  # noqa: BLE001
            logger.error(f"SaveProject failed: {exc!r}")
            return False

    def _require(self, command: str, payload: Dict[str, Any]) -> None:
        needed = set(COMMAND_FEATURES.get(command, set()))
        if command == "apply_grade":
            needed.add("cdl")
            if any(isinstance(g, dict) and g.get("lut_path") for g in payload.get("grades") or []):
                needed.add("lut")
        missing = sorted(f for f in needed if self.features.get(f) != "PASS")
        if missing:
            raise Unsupported(", ".join(missing))

    # ── command entry point ────────────────────────────────────────────
    def execute(self, command_id: str, command: str, payload: Dict[str, Any]) -> Result:
        start = time.monotonic()
        payload = dict(payload or {})

        def finish(ok: bool, value: Any = None, error: Optional[str] = None, method: Optional[str] = None) -> Result:
            if isinstance(value, dict):
                value = self.paths.map_payload(value, to_local=False)
            return Result(command_id=command_id, ok=ok, value=value, error=error, method=method or command,
                          resolve_version=self.resolve_version, duration_ms=int((time.monotonic() - start) * 1000))

        if command not in ALLOWED_COMMANDS or command not in _HANDLERS:
            return finish(False, error=f"no handler for command {command!r}")
        if not self.is_verified:
            return finish(False, error="resolve-api-not-verified: " + "; ".join(self._verified_errors))
        try:
            self._require(command, payload)
        except Unsupported as exc:
            features = str(exc).split(", ")
            return finish(False, value={"manual_steps": [MANUAL_STEPS[f] for f in features], "features": features},
                          error=f"unsupported: {exc} did not pass the probe on this Resolve; do it by hand")
        try:
            payload = self.paths.map_payload(payload, to_local=True)
        except PathMapError as exc:
            return finish(False, error=f"path-not-shared: {exc}")

        if command not in FILE_COMMANDS and not self._alive():
            if not self.reconnect(max_attempts=1, delay=0):
                return finish(False, error="resolve-not-connected (reconnect failed; is Resolve running?)")

        expected_project = payload.get("expected_project_name") or payload.get("project_name") or payload.get("name")
        expected_timeline = payload.get("expected_timeline_name") or payload.get("timeline_name")
        critical = bool(payload.get("critical"))
        backup_path: Optional[str] = None

        if command in RESOLVE_MUTATING_COMMANDS:
            if not expected_project:
                return finish(False, error="expected_project_name is required for mutating Resolve commands")
            if command in {"open_project", "create_project"}:
                if critical and self._current_project() is not None:
                    backup_path = self._backup(command_id, payload.get("archive_folder"))
                    if not backup_path:
                        return finish(False, error="critical .drp backup failed; command not executed")
            else:
                if not self.verify_project_identity(str(expected_project)):
                    return finish(False, error=f"project identity mismatch: expected {expected_project!r}")
                if command in TIMELINE_COMMANDS and expected_timeline and command != "import_otio":
                    if not self.verify_timeline_identity(str(expected_timeline)):
                        return finish(False, error=f"timeline identity mismatch: expected {expected_timeline!r}")
                if critical:
                    backup_path = self._backup(command_id, payload.get("archive_folder"))
                    if not backup_path:
                        return finish(False, error="critical .drp backup failed; command not executed")
        elif command in {"render_status", "photo_preview", "photo_export_status"} and expected_project:
            if not self.verify_project_identity(str(expected_project)):
                return finish(False, error=f"project identity mismatch: expected {expected_project!r}")
            if expected_timeline and not self.verify_timeline_identity(str(expected_timeline)):
                return finish(False, error=f"timeline identity mismatch: expected {expected_timeline!r}")

        try:
            ok, value, error, method = _HANDLERS[command](self, payload)
        except Exception as exc:  # noqa: BLE001
            ok, value, error, method = False, None, f"exception: {exc!r}", command
        if not ok and command not in FILE_COMMANDS and not self._alive():
            error = f"resolve-not-connected during {command}: {error or 'no answer'}"

        if ok and command in {"open_project", "create_project"} and not self.verify_project_identity(str(expected_project)):
            ok, error = False, f"project identity mismatch after {command}: expected {expected_project!r}"
        if ok and command in {"import_otio", "open_timeline", "create_timeline_from_clips"} and expected_timeline:
            if not self.verify_timeline_identity(str(expected_timeline)):
                ok, error = False, f"timeline identity mismatch after {command}: expected {expected_timeline!r}"
        if ok and command in RESOLVE_MUTATING_COMMANDS and command != "close_project" and not self._save_project():
            ok, error = False, "SaveProject failed after command execution"

        if backup_path:
            value = {**value, "backup_path": backup_path} if isinstance(value, dict) else {"result": value, "backup_path": backup_path}
        if isinstance(value, dict) and command not in FILE_COMMANDS:
            value = {**value, "project_name": self._object_name(self._current_project()), "resolve_version": self.resolve_version}
            if expected_timeline:
                value.setdefault("timeline_name", expected_timeline)
        return finish(ok, value=value, error=error, method=method)

    def verify_timeline(self, expected_clip_count: int, expected_duration_frames: Optional[int] = None) -> Dict[str, Any]:
        project = self._current_project()
        timeline = project.GetCurrentTimeline() if project is not None else None
        if timeline is None:
            return {"ok": False, "errors": ["no current timeline"]}
        errors: List[str] = []
        count = 0
        tracks = int(timeline.GetTrackCount("video") or 0)
        for index in range(1, tracks + 1):
            count += len(timeline.GetItemListInTrack("video", index) or [])
        duration = int(timeline.GetEndFrame() or 0) - int(timeline.GetStartFrame() or 0)
        if count != expected_clip_count:
            errors.append(f"clip count mismatch: expected {expected_clip_count}, got {count}")
        if expected_duration_frames is not None:
            tolerance = max(2, int(expected_duration_frames * 0.01))
            if abs(duration - expected_duration_frames) > tolerance:
                errors.append(f"duration mismatch: expected {expected_duration_frames} frames, got {duration} (tolerance ±{tolerance})")
        return {"ok": not errors, "clip_count": count, "duration_frames": duration, "video_track_count": tracks,
                "errors": errors}


# ── helpers ────────────────────────────────────────────────────────────

Handler = Tuple[bool, Any, Optional[str], str]


def _project(adapter: ResolveAdapter):
    return adapter._current_project()


def _media_pool(adapter: ResolveAdapter):
    project = _project(adapter)
    return project.GetMediaPool() if project is not None else None


def _timeline(adapter: ResolveAdapter):
    project = _project(adapter)
    return project.GetCurrentTimeline() if project is not None else None


def _fps(timeline: Any) -> float:
    try:
        return float(timeline.GetSetting("timelineFrameRate") or 0) or 30.0
    except (TypeError, ValueError):
        return 30.0


def _timecode(frame: int, fps: float) -> str:
    rate = int(round(fps))
    seconds, frames = divmod(int(frame), rate)
    return f"{seconds // 3600:02d}:{(seconds // 60) % 60:02d}:{seconds % 60:02d}:{frames:02d}"


def _norm(path: Any) -> str:
    return os.path.normcase(os.path.normpath(str(path))) if path else ""


def _source_path(item: Any) -> str:
    media = item.GetMediaPoolItem()
    return _norm(media.GetClipProperty("File Path")) if media is not None else ""


def _source_start(item: Any) -> Optional[int]:
    for method in ("GetSourceStartFrame", "GetLeftOffset"):
        try:
            value = getattr(item, method)()
        except Exception:  # noqa: BLE001
            continue
        if isinstance(value, (int, float)):
            return int(value)
    return None


def _track_items(timeline: Any, kind: str) -> List[Tuple[int, Any]]:
    found = []
    for index in range(1, int(timeline.GetTrackCount(kind) or 0) + 1):
        for item in timeline.GetItemListInTrack(kind, index) or []:
            found.append((index, item))
    return found


def _triple(value: Any, default: float) -> str:
    if isinstance(value, (list, tuple)) and len(value) == 3:
        numbers = [float(v) for v in value]
    else:
        numbers = [float(default if value is None else value)] * 3
    return " ".join(f"{n:.6g}" for n in numbers)


def _cdl_map(cdl: Dict[str, Any], node: int = 1) -> Dict[str, str]:
    """The README's SetCDL form: NodeIndex and three-number strings."""
    return {
        "NodeIndex": str(node),
        "Slope": _triple(cdl.get("slope"), 1.0),
        "Offset": _triple(cdl.get("offset"), 0.0),
        "Power": _triple(cdl.get("power"), 1.0),
        "Saturation": f"{float(cdl.get('saturation', 1.0)):.6g}",
    }


# ── handlers ───────────────────────────────────────────────────────────

def _h_ping(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    return True, {"pong": True, "verified": True}, None, "ping"


def _h_open_project(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    name = payload.get("name") or payload.get("expected_project_name")
    if not name:
        return False, None, "missing 'name'", "ProjectManager.LoadProject"
    project = adapter._pm.LoadProject(name)
    if project is None and payload.get("create_if_missing"):
        ok, value, error, method = _h_create_project(adapter, payload)
        return ok, {**(value or {}), "opened": name, "created": True}, error, method
    return project is not None, {"opened": name}, None if project else "LoadProject found no project with that name", "ProjectManager.LoadProject"


def _h_create_project(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    name = payload.get("name") or payload.get("expected_project_name")
    if not name:
        return False, None, "missing 'name'", "ProjectManager.CreateProject"
    project = adapter._pm.CreateProject(name)
    if project is None:
        return False, None, "CreateProject returned None (a project with this name may already exist)", "ProjectManager.CreateProject"
    # The timeline frame rate must be set before any media or timeline exists.
    settings = {k: str(v) for k, v in (payload.get("settings") or {}).items()}
    problems = []
    for key, value in settings.items():
        if not project.SetSetting(key, value) or str(project.GetSetting(key)) != value:
            problems.append(key)
    if problems:
        return False, {"created": name}, f"project settings not accepted: {', '.join(problems)}", "Project.SetSetting"
    return True, {"created": name, "settings": settings}, None, "ProjectManager.CreateProject"


def _h_save_project(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    ok = adapter._save_project()
    return ok, {"saved": ok}, None if ok else "SaveProject returned False", "ProjectManager.SaveProject"


def _h_export_drp(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    out_path = payload.get("output_path")
    name = adapter._object_name(_project(adapter))
    if not out_path or not name:
        return False, None, "missing 'output_path' or no open project", "ProjectManager.ExportProject"
    if os.path.exists(out_path):
        return False, None, f"refusing to overwrite {out_path}", "ProjectManager.ExportProject"
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    ok = adapter._pm.ExportProject(name, out_path, bool(payload.get("with_stills_and_luts", True)))
    size = os.path.getsize(out_path) if os.path.isfile(out_path) else 0
    verified = bool(ok and size > 0)
    return verified, {"exported": out_path, "size": size}, None if verified else "ExportProject did not produce a non-empty .drp", "ProjectManager.ExportProject"


def _import(adapter: ResolveAdapter, files: List[str]) -> Tuple[List[Any], Optional[str]]:
    pool = _media_pool(adapter)
    if pool is None:
        return [], "no media pool"
    items = pool.ImportMedia(list(files)) or []
    return list(items), None if items else "ImportMedia returned no clips"


def _h_import_media(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    files = payload.get("files") or []
    if not files:
        return False, None, "missing 'files'", "MediaPool.ImportMedia"
    missing = [p for p in files if not os.path.isfile(p)]
    if missing:
        return False, None, f"media files do not exist on this workstation: {missing[:5]}", "MediaPool.ImportMedia"
    items, error = _import(adapter, files)
    paths = {_norm(i.GetClipProperty("File Path")) for i in items}
    absent = [p for p in files if _norm(p) not in paths]
    if absent:
        return False, {"imported": len(items)}, f"not imported: {absent[:5]}", "MediaPool.ImportMedia"
    return True, {"imported": len(items), "files": files}, error, "MediaPool.ImportMedia"


def _h_create_bin(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    name = payload.get("bin_name") or payload.get("folder_name")
    pool = _media_pool(adapter)
    if not name or pool is None:
        return False, None, "missing 'bin_name'", "MediaPool.AddSubFolder"
    folder = pool.AddSubFolder(pool.GetRootFolder(), name)
    return folder is not None, {"bin": name}, None if folder else "AddSubFolder returned None", "MediaPool.AddSubFolder"


def _find_timeline(project: Any, name: str) -> Any:
    for index in range(1, int(project.GetTimelineCount() or 0) + 1):
        timeline = project.GetTimelineByIndex(index)
        if timeline is not None and timeline.GetName() == name:
            return timeline
    return None


def _h_import_otio(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    otio_path = payload.get("otio_path")
    name = payload.get("timeline_name") or "Davance Timeline"
    if not otio_path or not os.path.isfile(otio_path):
        return False, None, "missing or nonexistent 'otio_path'", "MediaPool.ImportTimelineFromFile"
    project = _project(adapter)
    existing = _find_timeline(project, name)
    if existing is not None:  # a repeated command must not import a second copy
        project.SetCurrentTimeline(existing)
        return True, {"timeline": name, "already_imported": True}, None, "Project.SetCurrentTimeline"
    local_otio = localize_otio(otio_path, adapter.paths)
    timeline = _media_pool(adapter).ImportTimelineFromFile(local_otio, {"timelineName": name, "importSourceClips": True})
    if timeline is None:
        return False, None, "ImportTimelineFromFile returned None (check the frame rate and that the media paths exist here)", "MediaPool.ImportTimelineFromFile"
    project.SetCurrentTimeline(timeline)
    applied: Dict[str, str] = {}
    for key, value in (payload.get("timeline_settings") or {}).items():
        # useCustomSettings goes first in the payload, so the size can be set on this timeline only.
        if not timeline.SetSetting(str(key), str(value)):
            return False, None, f"Timeline.SetSetting refused {key}={value}", "Timeline.SetSetting"
        applied[str(key)] = str(value)
    video_tracks = int(timeline.GetTrackCount("video") or 1)
    per_track = [len(timeline.GetItemListInTrack("video", i) or []) for i in range(1, video_tracks + 1)]
    value = {"timeline": name, "otio_path": otio_path, "video_clips": sum(per_track),
             "video_clips_per_track": per_track, "settings": applied}
    return True, value, None, "MediaPool.ImportTimelineFromFile"


def _h_open_timeline(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    """Make an existing timeline the current one (the highlight and the short are rendered from their own)."""
    name = payload.get("timeline_name")
    timeline = _find_timeline(_project(adapter), name) if name else None
    if timeline is None:
        return False, None, f"no timeline named {name!r} in this project", "Project.SetCurrentTimeline"
    if not _project(adapter).SetCurrentTimeline(timeline):
        return False, None, f"SetCurrentTimeline refused {name!r}", "Project.SetCurrentTimeline"
    return True, {"timeline": name}, None, "Project.SetCurrentTimeline"


def _h_create_timeline_from_clips(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    name = payload.get("timeline_name") or "Davance Timeline"
    clip_paths = payload.get("clip_paths") or []
    if not clip_paths:
        return False, None, "missing 'clip_paths'", "MediaPool.CreateTimelineFromClips"
    items, error = _import(adapter, clip_paths)
    if not items:
        return False, None, error, "MediaPool.CreateTimelineFromClips"
    timeline = _media_pool(adapter).CreateTimelineFromClips(name, items)
    if timeline is None:
        return False, None, "CreateTimelineFromClips returned None", "MediaPool.CreateTimelineFromClips"
    _project(adapter).SetCurrentTimeline(timeline)
    return True, {"timeline": name, "clip_count": len(items)}, None, "MediaPool.CreateTimelineFromClips"


def _add_marker(timeline: Any, marker: Dict[str, Any]) -> Tuple[bool, str]:
    """Add one marker, or confirm the same marker is already there (safe to repeat)."""
    frame = int(marker.get("frame", 0))
    name = str(marker.get("name") or "marker")
    custom = str(marker.get("custom_data") or f"davance:{name}")
    existing = (timeline.GetMarkers() or {}).get(frame)
    if isinstance(existing, dict):
        if existing.get("customData") == custom or existing.get("name") == name:
            return True, "already there"
        return False, f"frame {frame} already has another marker ({existing.get('name')!r})"
    ok = timeline.AddMarker(frame, str(marker.get("color") or "Blue"), name, str(marker.get("note") or ""),
                            max(1, int(marker.get("duration") or 1)), custom)
    if not ok:
        return False, f"AddMarker refused frame {frame}"
    back = (timeline.GetMarkers() or {}).get(frame)
    if not isinstance(back, dict) or back.get("name") != name:
        return False, f"marker at frame {frame} did not read back"
    return True, "added"


def _h_add_marker(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    ok, detail = _add_marker(_timeline(adapter), payload)
    return ok, {"marker": payload.get("name"), "frame": int(payload.get("frame", 0)), "detail": detail}, None if ok else detail, "Timeline.AddMarker"


def _h_add_markers(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    timeline = _timeline(adapter)
    results, errors = [], []
    for marker in payload.get("markers") or []:
        ok, detail = _add_marker(timeline, marker)
        results.append({"frame": int(marker.get("frame", 0)), "name": marker.get("name"), "result": detail})
        if not ok:
            errors.append(detail)
    return not errors, {"markers": results}, "; ".join(errors) or None, "Timeline.AddMarker"


def _h_apply_grade(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    """Apply the approved CDL, and a conversion LUT if given, to every clip cut from each source file."""
    timeline = _timeline(adapter)
    grades = {_norm(g.get("source_path")): g for g in payload.get("grades") or [] if isinstance(g, dict) and g.get("source_path")}
    if not grades:
        return False, None, "missing 'grades'", "TimelineItem.SetCDL"
    applied, errors = [], []
    used = set()
    missing_nodes: set = set()
    for track, item in _track_items(timeline, "video"):
        grade = grades.get(_source_path(item))
        if grade is None:
            continue
        used.add(_source_path(item))
        entry = {"track": track, "start": item.GetStart(), "clip": item.GetName()}
        cdl = _cdl_map(grade.get("cdl") or {})
        if not item.SetCDL(cdl):
            errors.append(f"SetCDL refused for {item.GetName()} at {item.GetStart()}")
            continue
        entry["cdl"] = cdl
        lut = grade.get("lut_path")
        if lut:
            if not os.path.isfile(lut):
                errors.append(f"LUT file not found on this workstation: {lut}")
                continue
            if not item.SetLUT(1, lut):
                errors.append(f"SetLUT refused {lut} for {item.GetName()}")
                continue
            entry["lut"] = lut
        # The look (node 2) and a creative LUT (node 3), only on a node the clip has: the API cannot add nodes.
        available = int(item.GetNumNodes() or 1)
        for node in grade.get("nodes") or []:
            index = int(node.get("index") or 0)
            if index > available:
                cdl = _cdl_map(node["cdl"], index) if node.get("cdl") else {}
                what = (f"Gain (slope) {cdl['Slope']}, Lift (offset) {cdl['Offset']}, Gamma (power) {cdl['Power']}, "
                        f"Saturation {cdl['Saturation']}") if cdl else f"the LUT {os.path.basename(str(node.get('lut_path')))}"
                missing_nodes.add((index, node.get("name") or f"node {index}", what))
                continue
            if node.get("cdl") and not item.SetCDL(_cdl_map(node["cdl"], index)):
                errors.append(f"SetCDL refused node {index} for {item.GetName()}")
            elif node.get("lut_path") and not item.SetLUT(index, node["lut_path"]):
                errors.append(f"SetLUT refused node {index} ({node['lut_path']}) for {item.GetName()}")
            else:
                entry.setdefault("nodes", []).append(index)
        applied.append(entry)
    unmatched = sorted(set(grades) - used)
    if unmatched:
        errors.append(f"no timeline clip comes from: {unmatched[:5]}")
    value = {"applied": applied, "clips": len(applied)}
    if missing_nodes and not errors:
        value["manual_steps"] = [
            f"Color page: add serial node {index} ({name}) to the graded clips and set {what}; the scripting API "
            "cannot add nodes" for index, name, what in sorted(missing_nodes)
        ]
        return False, value, "unsupported: the clips have fewer nodes than the grade plan; nodes 1 applied", "TimelineItem.SetCDL"
    return not errors, value, "; ".join(errors) or None, "TimelineItem.SetCDL"


def _h_apply_cdl(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    items = _timeline(adapter).GetItemListInTrack("video", 1) or []
    index = int(payload.get("clip_index", 0))
    if not 0 <= index < len(items):
        return False, None, "clip_index out of range", "TimelineItem.SetCDL"
    cdl = _cdl_map(payload)
    ok = items[index].SetCDL(cdl)
    return bool(ok), {"applied": bool(ok), "clip_index": index, "cdl": cdl}, None if ok else "SetCDL returned False", "TimelineItem.SetCDL"


def _h_apply_lut(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    lut = payload.get("lut_path")
    items = _timeline(adapter).GetItemListInTrack("video", 1) or []
    index = int(payload.get("clip_index", 0))
    if not lut or not os.path.isfile(lut):
        return False, None, "missing or nonexistent 'lut_path'", "TimelineItem.SetLUT"
    if not 0 <= index < len(items):
        return False, None, "clip_index out of range", "TimelineItem.SetLUT"
    ok = items[index].SetLUT(int(payload.get("node_index", 1)), lut)
    return bool(ok), {"applied": bool(ok), "clip_index": index, "lut": lut}, None if ok else "SetLUT returned False", "TimelineItem.SetLUT"


def _title_text(item: Any) -> Tuple[Any, Optional[str]]:
    comp = item.GetFusionCompByIndex(1) if item is not None else None
    tools = comp.GetToolList(False, "TextPlus") if comp is not None else None
    tool = next(iter((tools or {}).values()), None)
    return (tool, tool.GetInput("StyledText")) if tool is not None else (None, None)


def _h_insert_title(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    """Insert a Fusion title at a frame (relative to the timeline start) and set its text."""
    title = str(payload.get("title_name") or "Text+")
    text = str(payload.get("text") or "")
    timeline = _timeline(adapter)
    fps = _fps(timeline)
    at = int(timeline.GetStartFrame()) + int(payload.get("record_frame", 0))
    for _, item in _track_items(timeline, "video"):  # a repeated command must not add a second title
        if item.GetName() == title and int(item.GetStart()) == at:
            tool, current = _title_text(item)
            if current == text:
                return True, {"title": title, "start": at, "already_inserted": True}, None, "Timeline.InsertFusionTitleIntoTimeline"
    picture_before = len(timeline.GetItemListInTrack("video", 1) or [])
    if not timeline.SetCurrentTimecode(_timecode(at, fps)):
        return False, None, "SetCurrentTimecode refused the title position", "Timeline.SetCurrentTimecode"
    item = timeline.InsertFusionTitleIntoTimeline(title)
    if item is None:
        return False, None, f"InsertFusionTitleIntoTimeline({title!r}) returned None", "Timeline.InsertFusionTitleIntoTimeline"
    if len(timeline.GetItemListInTrack("video", 1) or []) != picture_before:
        return False, None, "the title changed the picture track; restore the .drp backup", "Timeline.InsertFusionTitleIntoTimeline"
    if int(item.GetStart()) != at:
        return False, None, f"title placed at {item.GetStart()}, expected {at}", "Timeline.InsertFusionTitleIntoTimeline"
    tool, _ = _title_text(item)
    if tool is None:
        return False, None, "the title has no Text+ tool to set the text in", "FusionComp.GetToolList"
    tool.SetInput("StyledText", text)
    if tool.GetInput("StyledText") != text:
        return False, None, "the title text did not read back", "Tool.SetInput"
    return True, {"title": title, "start": at, "text": text}, None, "Timeline.InsertFusionTitleIntoTimeline"


def _h_place_audio(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    """Put each cleaned audio file under the picture cut from its source, on its own track.

    Track A1 (the camera sound) is switched off only when every picture clip got cleaned sound.
    """
    timeline = _timeline(adapter)
    placements = {_norm(p.get("source_path")): p.get("cleaned_path") for p in payload.get("placements") or []
                  if isinstance(p, dict) and p.get("source_path") and p.get("cleaned_path")}
    if not placements:
        return False, None, "missing 'placements'", "MediaPool.AppendToTimeline"
    missing = [c for c in placements.values() if not os.path.isfile(c)]
    if missing:
        return False, None, f"cleaned audio not found on this workstation: {missing[:5]}", "MediaPool.AppendToTimeline"
    items, error = _import(adapter, sorted(set(placements.values())))
    by_path = {_norm(i.GetClipProperty("File Path")): i for i in items}
    picture = timeline.GetItemListInTrack("video", 1) or []
    track_name_key = "davance-cleaned"
    # Reuse the track this command made before (all its clips are cleaned files), else add one.
    target = None
    cleaned_set = {_norm(c) for c in placements.values()}
    for index in range(2, int(timeline.GetTrackCount("audio") or 0) + 1):
        existing = timeline.GetItemListInTrack("audio", index) or []
        if existing and all(_source_path(i) in cleaned_set for i in existing):
            target = index
    if target is None:
        if not timeline.AddTrack("audio", "stereo"):
            return False, None, "AddTrack('audio') refused", "Timeline.AddTrack"
        target = int(timeline.GetTrackCount("audio"))
    already = {(int(i.GetStart()), _source_path(i)) for i in timeline.GetItemListInTrack("audio", target) or []}
    placed, errors, uncovered = [], [], []
    for clip in picture:
        cleaned = placements.get(_source_path(clip))
        if not cleaned:
            uncovered.append(clip.GetName())
            continue
        media = by_path.get(_norm(cleaned))
        source_in = _source_start(clip)
        start, duration = int(clip.GetStart()), int(clip.GetDuration())
        if media is None or source_in is None:
            errors.append(f"cannot place cleaned audio for {clip.GetName()}")
            continue
        if (start, _norm(cleaned)) in already:
            placed.append({"start": start, "file": cleaned, "already_placed": True})
            continue
        result = _media_pool(adapter).AppendToTimeline([{
            "mediaPoolItem": media, "startFrame": source_in, "endFrame": source_in + duration,
            "mediaType": 2, "trackIndex": target, "recordFrame": start,
        }]) or []
        if len(result) != 1 or int(result[0].GetStart()) != start or int(result[0].GetDuration()) != duration:
            got = [(int(r.GetStart()), int(r.GetDuration())) for r in result]
            errors.append(f"cleaned audio for {clip.GetName()} placed at {got}, expected ({start}, {duration})")
            continue
        placed.append({"start": start, "duration": duration, "file": cleaned})
    a1_off = False
    if not errors and not uncovered:
        a1_off = bool(timeline.SetTrackEnable("audio", 1, False))
        if not a1_off:
            errors.append("could not switch off A1 (the camera sound)")
    value = {"track": target, "placed": placed, "camera_sound_switched_off": a1_off, "label": track_name_key,
             "kept_camera_sound_for": uncovered}
    return not errors, value, "; ".join(errors) or None, "MediaPool.AppendToTimeline"


def _place_on_tracks(adapter: ResolveAdapter, groups: List[List[Dict[str, Any]]], track_type: str) -> Handler:
    """Lay each group of files on a track of its own, at their times; safe to repeat.

    A track is reused when every clip on it comes from the group's files (this command made it before).
    """
    timeline = _timeline(adapter)
    files = sorted({_norm(i["path"]) for g in groups for i in g})
    missing = [f for f in files if not os.path.isfile(f)]
    if missing:
        return False, None, f"files not found on this workstation: {missing[:5]}", "MediaPool.ImportMedia"
    items, error = _import(adapter, files)
    by_path = {_norm(i.GetClipProperty("File Path")): i for i in items}
    fps = _fps(timeline)
    origin = int(timeline.GetStartFrame() or 0)
    media_type = 1 if track_type == "video" else 2
    placed, errors, used_tracks = [], [], []
    for group in groups:
        group_files = {_norm(i["path"]) for i in group}
        target = None
        for index in range(2, int(timeline.GetTrackCount(track_type) or 0) + 1):
            existing = timeline.GetItemListInTrack(track_type, index) or []
            if existing and all(_source_path(i) in group_files for i in existing) and index not in used_tracks:
                target = index
        if target is None:
            if not timeline.AddTrack(track_type, "stereo" if track_type == "audio" else None):
                return False, None, f"AddTrack('{track_type}') refused", "Timeline.AddTrack"
            target = int(timeline.GetTrackCount(track_type))
        used_tracks.append(target)
        already = {(int(i.GetStart()), _source_path(i)) for i in timeline.GetItemListInTrack(track_type, target) or []}
        for item in group:
            path = _norm(item["path"])
            media = by_path.get(path)
            start = origin + int(round(float(item.get("record_seconds") or 0) * fps))
            frames = max(1, int(round(float(item["seconds"]) * fps)))
            if media is None:
                errors.append(f"{os.path.basename(path)} was not imported")
                continue
            if (start, path) in already:
                placed.append({"track": target, "start": start, "file": path, "already_placed": True})
                continue
            result = _media_pool(adapter).AppendToTimeline([{
                "mediaPoolItem": media, "startFrame": 0, "endFrame": frames,
                "mediaType": media_type, "trackIndex": target, "recordFrame": start,
            }]) or []
            if len(result) != 1 or int(result[0].GetStart()) != start:
                errors.append(f"{os.path.basename(path)} was not placed at frame {start}")
                continue
            placed.append({"track": target, "start": start, "frames": frames, "file": path})
    return not errors, {"tracks": used_tracks, "placed": placed}, "; ".join(errors) or error, "MediaPool.AppendToTimeline"


def _h_place_graphics(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    """Graphics (full-frame PNGs with transparency) on one video track above the picture."""
    graphics = [g for g in payload.get("graphics") or [] if isinstance(g, dict) and g.get("path") and g.get("seconds")]
    if not graphics:
        return False, None, "missing 'graphics'", "MediaPool.AppendToTimeline"
    return _place_on_tracks(adapter, [graphics], "video")


def _h_place_mix(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    """The finished stems (voice, music, effects), each on its own audio track from the start; the camera sound off."""
    stems = [s for s in payload.get("stems") or [] if isinstance(s, dict) and s.get("path") and s.get("seconds")]
    if not stems:
        return False, None, "missing 'stems'", "MediaPool.AppendToTimeline"
    ok, value, error, call = _place_on_tracks(adapter, [[s] for s in stems], "audio")
    if ok:
        timeline = _timeline(adapter)
        value["camera_sound_switched_off"] = bool(timeline.SetTrackEnable("audio", 1, False))
        if not value["camera_sound_switched_off"]:
            return False, value, "could not switch off A1 (the camera sound)", "Timeline.SetTrackEnable"
    return ok, value, error, call


_FORMAT_FOR_EXT = {".mp4": "mp4", ".mov": "mov"}
_CODEC_WORDS = {"h264": "H.264", "h265": "H.265", "prores": "Apple ProRes 422 HQ"}


def _h_render_add_job(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    given = dict(payload.get("settings") or {})
    output_path = payload.get("output_path") or given.get("OutputPath")
    if not output_path:
        return False, None, "missing 'output_path'", "Project.AddRenderJob"
    if os.path.exists(output_path):
        return False, None, f"render output already exists: {output_path}", "Project.AddRenderJob"
    ext = os.path.splitext(output_path)[1].lower()
    render_format = _FORMAT_FOR_EXT.get(ext)
    if render_format is None:
        return False, None, f"unsupported output type {ext!r}", "Project.SetCurrentRenderFormatAndCodec"
    project = _project(adapter)
    wanted = _CODEC_WORDS.get(str(given.get("VideoCodec") or "h264").lower(), "H.264")
    codecs = project.GetRenderCodecs(render_format) or {}
    codec = next((value for label, value in codecs.items() if str(label).lower() == wanted.lower()), None)
    if codec is None:
        return False, None, f"{wanted} is not offered for {render_format} by this Resolve: {sorted(codecs)}", "Project.GetRenderCodecs"
    if not project.SetCurrentRenderFormatAndCodec(render_format, codec):
        return False, None, f"SetCurrentRenderFormatAndCodec({render_format}, {codec}) refused", "Project.SetCurrentRenderFormatAndCodec"
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    settings = {
        "SelectAllFrames": True,  # the whole timeline; MarkIn/MarkOut are ignored
        "TargetDir": str(Path(output_path).parent),
        "CustomName": Path(output_path).stem,
        "ExportVideo": True,
        "ExportAudio": True,
    }
    for key in ("FormatWidth", "FormatHeight", "FrameRate"):
        if given.get(key):
            settings[key] = given[key]
    if not project.SetRenderSettings(settings):
        return False, None, f"SetRenderSettings refused {sorted(settings)}", "Project.SetRenderSettings"
    job_id = project.AddRenderJob()
    if not job_id:
        return False, None, "AddRenderJob returned no job ID", "Project.AddRenderJob"
    return True, {"job_id": str(job_id), "output_path": output_path, "format": render_format, "codec": codec}, None, "Project.AddRenderJob"


def _h_render_start(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    job_id = payload.get("job_id")
    if not job_id:
        return False, None, "missing 'job_id'", "Project.StartRendering"
    ok = _project(adapter).StartRendering([str(job_id)], False)
    return bool(ok), {"started": bool(ok), "job_id": str(job_id)}, None if ok else "StartRendering returned False", "Project.StartRendering"


def _normalize_render_status(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        status = raw.get("JobStatus") or raw.get("status") or ""
        progress = raw.get("CompletionPercentage", raw.get("progress_percent"))
        error = raw.get("Error") or raw.get("error")
    else:
        status, progress, error = str(raw or ""), None, None
    normalized = str(status).strip().lower().replace(" ", "_")
    aliases = {
        "complete": "completed", "completed": "completed", "done": "completed", "finished": "completed",
        "rendering": "rendering", "in_progress": "rendering", "running": "rendering",
        "ready": "queued", "queued": "queued", "pending": "queued", "waiting": "queued",
        "failed": "failed", "failure": "failed", "error": "failed",
        "cancelled": "cancelled", "canceled": "cancelled", "stopped": "cancelled",
    }
    try:
        progress_value = float(progress) if progress is not None else None
    except (TypeError, ValueError):
        progress_value = None
    return {"status": aliases.get(normalized, normalized or "unknown"), "progress_percent": progress_value,
            "error": error, "raw_status": raw}


def _h_render_status(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    job_id = payload.get("job_id")
    if not job_id:
        return False, None, "missing 'job_id'", "Project.GetRenderJobStatus"
    raw = _project(adapter).GetRenderJobStatus(str(job_id))
    if not raw:
        return False, None, f"render job not found: {job_id}", "Project.GetRenderJobStatus"
    value = _normalize_render_status(raw)
    value["job_id"] = str(job_id)
    return True, value, None, "Project.GetRenderJobStatus"


def _h_render_cancel(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    job_id = payload.get("job_id")
    if not job_id:
        return False, None, "missing 'job_id'", "Project.StopRendering"
    project = _project(adapter)
    project.StopRendering()  # returns None by design; check the effect instead
    deadline = time.monotonic() + float(payload.get("wait_seconds", 10))
    while project.IsRenderingInProgress() and time.monotonic() < deadline:
        time.sleep(0.2)
    if project.IsRenderingInProgress():
        return False, None, "rendering is still in progress after StopRendering", "Project.StopRendering"
    raw = project.GetRenderJobStatus(str(job_id))
    status = _normalize_render_status(raw) if raw else None
    return True, {"cancelled": True, "job_id": str(job_id), "status": status}, None, "Project.StopRendering"


def _h_close_project(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    project = _project(adapter)
    if project is None:
        return False, None, "no open project", "ProjectManager.CloseProject"
    ok = adapter._pm.CloseProject(project)
    return bool(ok), {"closed": bool(ok)}, None if ok else "CloseProject returned False", "ProjectManager.CloseProject"


# Fusion templates the planning agent may name. None is checked in Resolve yet;
# only "Text+" (built into Resolve's Fusion Titles) is inserted automatically.
_FUSION_TEMPLATE_ALLOW_LIST = {
    "Title01-FadeIn": {"type": "title"},
    "Title02-SlideLeft": {"type": "title"},
    "LowerThird01-LeftBar": {"type": "lower_third"},
    "LowerThird02-Underline": {"type": "lower_third"},
    "Logo01-SpinIn": {"type": "logo"},
    "Logo02-FadeScale": {"type": "logo"},
    "Intro01-TitleCard": {"type": "intro"},
    "Outro01-EndCard": {"type": "outro"},
    "Map01-PinDrop": {"type": "map"},
    "TextAnimation01-TypeWriter": {"type": "text_animation"},
}


def _h_validate_template(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    template_id = payload.get("template_id")
    if template_id not in _FUSION_TEMPLATE_ALLOW_LIST:
        return False, None, f"template {template_id!r} not in allow-list", "Fusion.ValidateTemplate"
    return True, {"template_id": template_id, "type": _FUSION_TEMPLATE_ALLOW_LIST[template_id]["type"],
                  "verified": False}, None, "Fusion.ValidateTemplate"


def _run_file_command(cmd: List[str], output_path: str, method: str) -> Handler:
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


def _h_audio_cleanup(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    input_path, output_path = payload.get("input_path"), payload.get("output_path")
    if not input_path or not output_path or not os.path.isfile(input_path):
        return False, None, "missing or nonexistent input_path/output_path", "ffmpeg.audio_cleanup"
    if os.path.realpath(input_path) == os.path.realpath(output_path):
        return False, None, "audio cleanup must not overwrite the original", "ffmpeg.audio_cleanup"
    target, peak = float(payload.get("target_lufs", -16.0)), float(payload.get("true_peak", -1.5))
    cmd = ["ffmpeg", "-n", "-v", "error", "-i", input_path, "-af", f"afftdn=nf=-25,loudnorm=I={target}:TP={peak}:LRA=11",
           "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", output_path]
    return _run_file_command(cmd, output_path, "ffmpeg.audio_cleanup")


def _h_render_proxy(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    source_path, output_path = payload.get("source_path"), payload.get("output_path")
    if not source_path or not output_path or not os.path.isfile(source_path):
        return False, None, "missing or nonexistent source_path/output_path", "ffmpeg.render_proxy"
    if os.path.realpath(source_path) == os.path.realpath(output_path):
        return False, None, "proxy render must not overwrite the source", "ffmpeg.render_proxy"
    cmd = ["ffmpeg", "-n", "-v", "error", "-i", source_path, "-vf", "scale=1280:-2", "-c:v", "libx264",
           "-preset", "fast", "-crf", "23", "-c:a", "aac", "-b:a", "96k", output_path]
    return _run_file_command(cmd, output_path, "ffmpeg.render_proxy")


# ── photo page ─────────────────────────────────────────────────────────

PHOTO_VERSION_PREFIX = "davance-"
PHOTO_EFFECTS = {"face_refinement": "face refinement"}  # recipe name -> words in Resolve's effect name


def _resolve_constant(adapter: ResolveAdapter, name: Any) -> Any:
    """Resolve's own constants (PHOTO_LOOK_WARM, PHOTO_FORMAT_JPEG, ...) are attributes of the resolve object."""
    if isinstance(name, str) and name.startswith("PHOTO_"):
        value = getattr(adapter._resolve, name, None)
        if value is None:
            raise ValueError(f"this Resolve has no {name}")
        return value
    return name


def _albums(project: Any) -> List[Any]:
    count = int(project.GetPhotoAlbumCount() or 0)
    return [a for a in (project.GetPhotoAlbumByIndex(i) for i in range(1, count + 1)) if a is not None]


def _album(project: Any, name: str) -> Optional[Any]:
    return next((a for a in _albums(project) if a.GetName() == name), None)


def _album_items(album: Any) -> Dict[str, Any]:
    """{normalised file path: photo album item}."""
    found = {}
    for item in album.GetPhotoList() or []:
        media = item.GetMediaPoolItem()
        if media is not None:
            found[_norm(media.GetClipProperty("File Path"))] = item
    return found


def _pool_items(pool: Any, files: List[str]) -> Tuple[Dict[str, Any], Optional[str]]:
    """Media pool items for the files: those already imported are reused, the rest imported once."""
    wanted = {_norm(f): f for f in files}
    have: Dict[str, Any] = {}
    root = pool.GetRootFolder()
    stack = [root] if root is not None else []
    while stack:
        folder = stack.pop()
        for clip in folder.GetClipList() or []:
            path = _norm(clip.GetClipProperty("File Path"))
            if path in wanted:
                have[path] = clip
        stack.extend(folder.GetSubFolderList() or [])
    missing = [wanted[p] for p in wanted if p not in have]
    error = None
    if missing:
        for clip in pool.ImportMedia(missing) or []:
            have[_norm(clip.GetClipProperty("File Path"))] = clip
        absent = [p for p in missing if _norm(p) not in have]
        error = f"not imported: {absent[:5]}" if absent else None
    return have, error


def _h_photo_album(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    """Import the photos (once) and put them in the album, creating it if needed. Nothing is removed."""
    name = payload.get("album_name")
    files = [p.get("path") for p in payload.get("photos") or [] if isinstance(p, dict) and p.get("path")]
    if not name or not files:
        return False, None, "missing 'album_name' or 'photos'", "MediaPool.CreatePhotoAlbumFromPhotos"
    absent = [f for f in files if not os.path.isfile(f)]
    if absent:
        return False, None, f"photos do not exist on this workstation: {absent[:5]}", "MediaPool.ImportMedia"
    project, pool = _project(adapter), _media_pool(adapter)
    clips, error = _pool_items(pool, files)
    if error:
        return False, {"imported": len(clips)}, error, "MediaPool.ImportMedia"
    album = _album(project, name)
    created = album is None
    if created:
        album = pool.CreatePhotoAlbumFromPhotos(name, [clips[_norm(f)] for f in files])
        if album is None:
            return False, None, "CreatePhotoAlbumFromPhotos returned None", "MediaPool.CreatePhotoAlbumFromPhotos"
    else:
        present = _album_items(album)
        to_add = [clips[_norm(f)] for f in files if _norm(f) not in present]
        if to_add:
            if not project.SetCurrentPhotoAlbum(album):
                return False, None, "SetCurrentPhotoAlbum refused the album", "Project.SetCurrentPhotoAlbum"
            pool.AddToPhotoAlbum(to_add)
    present = _album_items(album)
    missing = [f for f in files if _norm(f) not in present]
    if missing:
        return False, {"album": name}, f"not in the album: {missing[:5]}", "MediaPool.AddToPhotoAlbum"
    return True, {"album": name, "created": created, "photos": len(files), "engine": "resolve"}, None, \
        "MediaPool.CreatePhotoAlbumFromPhotos"


def _crop_edges(item: Any, box: List[float]) -> Dict[str, float]:
    """Pixels cut from each edge (of the upright photo) for a crop box given as fractions."""
    media = item.GetMediaPoolItem()
    width, height = (int(v) for v in str(media.GetClipProperty("Resolution") or "0x0").lower().split("x")[:2])
    props = item.GetProperties() or {}
    if str(props.get("ImageOrientation", 0)) in {"90", "270", "-90"}:
        width, height = height, width
    x0, y0, x1, y1 = (float(v) for v in box)
    return {"CropLeft": round(x0 * width), "CropRight": round((1 - x1) * width),
            "CropTop": round(y0 * height), "CropBottom": round((1 - y1) * height)}


def _photo_effect(adapter: ResolveAdapter, name: str) -> Optional[Dict[str, Any]]:
    words = PHOTO_EFFECTS.get(name)
    effects = adapter._resolve.GetEffectsList("photo") or [] if words else []
    return next((e for e in effects if words in str(e.get("name", "")).lower()), None)


def _apply_one(adapter: ResolveAdapter, item: Any, recipe: Dict[str, Any], version: str) -> Dict[str, Any]:
    done: Dict[str, Any] = {"photo": recipe.get("photo"), "version": version, "manual_steps": []}
    if version not in (item.GetVersionNameList() or []):
        if not item.AddVersion(version):
            raise RuntimeError(f"AddVersion({version}) refused")
    if not item.LoadVersionByName(version):
        raise RuntimeError(f"LoadVersionByName({version}) refused")
    cdl = {k: str(v) for k, v in (recipe.get("cdl") or {}).items()}
    if cdl and not item.SetCDL(cdl):
        raise RuntimeError("SetCDL refused")
    props = dict(recipe.get("properties") or {})
    box = props.pop("crop_box", None)
    if box:
        props.update(_crop_edges(item, box))
        props.setdefault("CropRatio", "PHOTO_CROP_RATIO_CUSTOM")
        props.setdefault("CropLockAspectRatio", False)
    props = {k: _resolve_constant(adapter, v) for k, v in props.items()}
    if props and not item.SetProperties(props):
        raise RuntimeError(f"SetProperties refused {sorted(props)}")
    done["properties"] = sorted(props)
    comps = []
    for comp_path in recipe.get("fusion_comps") or []:
        stem = Path(comp_path).stem
        if stem in (item.GetFusionCompNameList() or []):
            comps.append(stem)
            continue
        before = set(item.GetFusionCompNameList() or [])
        if not os.path.isfile(comp_path) or item.ImportFusionComp(localize_comp(comp_path, adapter.paths)) is None:
            raise RuntimeError(f"ImportFusionComp refused {comp_path}")
        added = [n for n in item.GetFusionCompNameList() or [] if n not in before]
        if added and added[0] != stem:
            item.RenameFusionCompByName(added[0], stem)
        comps.append(stem)
    done["fusion_comps"] = comps
    effects = []
    for name in recipe.get("effects") or []:
        info = _photo_effect(adapter, name)
        if info is None:
            done["manual_steps"].append(f"{name.replace('_', ' ')}: not offered by this Resolve; add it by hand")
            continue
        present = [e.GetInfo().get("id") for e in item.GetEffects(info.get("category", "ofx")) or []]
        if info.get("id") not in present and item.AddEffect(info.get("category", "ofx"), info.get("id")) is None:
            raise RuntimeError(f"AddEffect refused {info.get('name')}")
        effects.append(info.get("name"))
    done["effects"] = effects
    return done


def _h_photo_apply(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    """Each recipe as its own colour version ("davance-<version>"); earlier versions stay, so nothing is lost."""
    name, version = payload.get("album_name"), payload.get("version")
    recipes = payload.get("recipes") or []
    if not name or not version or not recipes:
        return False, None, "missing 'album_name', 'version' or 'recipes'", "PhotoAlbumItem.SetCDL"
    album = _album(_project(adapter), name)
    if album is None:
        return False, None, f"no photo album named {name!r}", "Project.GetPhotoAlbumByIndex"
    items = _album_items(album)
    applied = []
    for recipe in recipes:
        item = items.get(_norm(recipe.get("file_path")))
        if item is None:
            return False, {"applied": applied}, f"{recipe.get('file_path')} is not in the album", "PhotoAlbum.GetPhotoList"
        try:
            applied.append(_apply_one(adapter, item, recipe, PHOTO_VERSION_PREFIX + str(version)))
        except (RuntimeError, ValueError) as exc:
            return False, {"applied": applied}, f"{os.path.basename(str(recipe.get('file_path')))}: {exc}", \
                "PhotoAlbumItem.SetCDL"
    return True, {"album": name, "applied": applied}, None, "PhotoAlbumItem.SetCDL"


def _find_item(adapter: ResolveAdapter, file_path: str) -> Optional[Any]:
    for album in _albums(_project(adapter)):
        item = _album_items(album).get(_norm(file_path))
        if item is not None:
            return item
    return None


def _h_photo_preview(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    """The photo as its current version makes it, as a JPEG."""
    file_path, output_path = payload.get("file_path"), payload.get("output_path")
    if not file_path or not output_path:
        return False, None, "missing 'file_path' or 'output_path'", "PhotoAlbumItem.ExportFrame"
    item = _find_item(adapter, file_path)
    if item is None:
        return False, None, f"{file_path} is in no photo album", "PhotoAlbum.GetPhotoList"
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    result = item.ExportFrame({"outputType": "file", "filePath": output_path,
                               "maxDimension": int(payload.get("max_dimension") or 1600), "quality": 90}) or {}
    ok = bool(result.get("success")) and os.path.isfile(output_path) and os.path.getsize(output_path) > 0
    return ok, {"path": output_path, "width": result.get("width"), "height": result.get("height")}, \
        None if ok else (result.get("error") or "ExportFrame wrote no file"), "PhotoAlbumItem.ExportFrame"


_PHOTO_FORMATS = {"jpeg": ("PHOTO_FORMAT_JPEG", ".jpg"), "png": ("PHOTO_FORMAT_PNG", ".png"),
                  "tiff": ("PHOTO_FORMAT_TIFF", ".tif")}


def _h_photo_export(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    """Export the kept photos: an album of just those, with your settings, as a render job. Returns the job."""
    name, target = payload.get("album_name"), payload.get("target_dir")
    files = payload.get("files") or []
    settings = payload.get("settings") or {}
    if not name or not target or not files:
        return False, None, "missing 'album_name', 'target_dir' or 'files'", "Project.AddRenderJob"
    if settings.get("format", "jpeg") not in _PHOTO_FORMATS:
        return False, None, f"unknown format {settings.get('format')!r}", "Project.SetPhotoRenderSettings"
    if os.path.isdir(target) and os.listdir(target):
        return False, None, f"refusing to export into a folder that has files: {target}", "Project.SetPhotoRenderSettings"
    ok, value, error, method = _h_photo_album(adapter, {"album_name": name, "photos": [{"path": f} for f in files]})
    if not ok:
        return ok, value, error, method
    project = _project(adapter)
    album = _album(project, name)
    if len(_album_items(album)) != len(files):
        return False, None, f"the export album {name!r} holds other photos too", "PhotoAlbum.GetPhotoList"
    if not project.SetCurrentPhotoAlbum(album):
        return False, None, "SetCurrentPhotoAlbum refused the album", "Project.SetCurrentPhotoAlbum"
    fmt_name, _ = _PHOTO_FORMATS[settings.get("format", "jpeg")]
    render = {"TargetDir": target, "UsePhotoAlbumName": True, "FilenameDigits": 3,
              "Format": _resolve_constant(adapter, fmt_name), "BitDepth": int(settings.get("bit_depth", 8)),
              "IncludeMetadata": bool(settings.get("metadata", True))}
    if settings.get("format", "jpeg") == "jpeg":
        render["ManualQualityPercent"] = int(settings.get("quality", 92))
    if settings.get("long_side"):
        render.update(ScaleMode=_resolve_constant(adapter, "PHOTO_SCALE_LONG_SIDE"),
                      ScaleLongSide=int(settings["long_side"]), AllowEnlarge=False)
    Path(target).mkdir(parents=True, exist_ok=True)
    if not project.SetPhotoRenderSettings(render):
        return False, None, f"SetPhotoRenderSettings refused {sorted(render)}", "Project.SetPhotoRenderSettings"
    job_id = project.AddRenderJob()
    if not job_id:
        return False, None, "AddRenderJob returned no job ID", "Project.AddRenderJob"
    if not project.StartRendering([str(job_id)], False):
        return False, {"job_id": str(job_id)}, "StartRendering returned False", "Project.StartRendering"
    return True, {"job_id": str(job_id), "album": name, "target_dir": target, "files": files}, None, "Project.StartRendering"


def _h_photo_export_status(adapter: ResolveAdapter, payload: Dict[str, Any]) -> Handler:
    """The export job's state; when it is done, the written files, in album order, each with its photo."""
    job_id, target = payload.get("job_id"), payload.get("target_dir")
    sources = payload.get("files") or []
    if not job_id or not target:
        return False, None, "missing 'job_id' or 'target_dir'", "Project.GetRenderJobStatus"
    raw = _project(adapter).GetRenderJobStatus(str(job_id))
    if not raw:
        return False, None, f"render job not found: {job_id}", "Project.GetRenderJobStatus"
    value = _normalize_render_status(raw)
    value["job_id"] = str(job_id)
    if value["status"] == "completed":
        written = sorted(str(p) for p in Path(target).iterdir() if p.is_file()) if os.path.isdir(target) else []
        if len(written) != len(sources):
            return False, value, f"{len(written)} file(s) written for {len(sources)} photo(s)", "Project.GetRenderJobStatus"
        # NOT VERIFIED against a real Resolve: files are numbered in album order.
        value["photo_files"] = [{"source_path": s, "path": w} for s, w in zip(sources, written)]
        value["files"] = written
    return True, value, None, "Project.GetRenderJobStatus"


_HANDLERS = {
    "ping": _h_ping,
    "open_project": _h_open_project,
    "create_project": _h_create_project,
    "save_project": _h_save_project,
    "export_drp": _h_export_drp,
    "import_media": _h_import_media,
    "create_bin": _h_create_bin,
    "import_otio": _h_import_otio,
    "open_timeline": _h_open_timeline,
    "create_timeline_from_clips": _h_create_timeline_from_clips,
    "add_marker": _h_add_marker,
    "add_markers": _h_add_markers,
    "apply_grade": _h_apply_grade,
    "apply_cdl": _h_apply_cdl,
    "apply_lut": _h_apply_lut,
    "insert_title": _h_insert_title,
    "place_audio": _h_place_audio,
    "place_graphics": _h_place_graphics,
    "place_mix": _h_place_mix,
    "validate_template": _h_validate_template,
    "render_add_job": _h_render_add_job,
    "render_start": _h_render_start,
    "render_status": _h_render_status,
    "render_cancel": _h_render_cancel,
    "close_project": _h_close_project,
    "audio_cleanup": _h_audio_cleanup,
    "render_proxy": _h_render_proxy,
    "photo_album": _h_photo_album,
    "photo_apply": _h_photo_apply,
    "photo_preview": _h_photo_preview,
    "photo_export": _h_photo_export,
    "photo_export_status": _h_photo_export_status,
}
