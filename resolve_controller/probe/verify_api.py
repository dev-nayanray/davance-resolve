"""Resolve Studio 20 workstation acceptance probe.

This probe produces a structured acceptance report. It writes
RESOLVE_API_VERIFIED.json only when every required check passes. A skipped
or failed disposable-project/media/OTIO/marker/save/DRP/render step is not
verification.

Example:
    python -m probe.verify_api \
      --test-clip /path/to/short-clip.mp4 \
      --test-otio /path/to/timeline.otio \
      --archive-folder /path/to/project/14_Archive
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import socket
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
try:
    from controller.adapter import REQUIRED_CAPABILITIES, REQUIRED_CHECKS, validate_verified_report
except Exception:  # pragma: no cover - probe diagnostics should still run
    REQUIRED_CAPABILITIES = {}
    REQUIRED_CHECKS = set()
    validate_verified_report = lambda report: ["adapter validation unavailable"]  # noqa: E731


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _check(report: Dict[str, Any], name: str, status: str, detail: str = "", evidence: Any = None) -> None:
    checks = report.setdefault("checks", [])
    existing = next((item for item in checks if item.get("name") == name), None)
    payload = {"name": name, "status": status.upper(), "detail": detail, "evidence": evidence}
    if existing is None:
        checks.append(payload)
    else:
        existing.update(payload)


def _major_version(value: Any) -> Optional[int]:
    if isinstance(value, (list, tuple)) and value:
        try:
            return int(value[0])
        except (TypeError, ValueError):
            return None
    match = re.search(r"\b(\d+)(?:\.\d+)?\b", str(value or ""))
    return int(match.group(1)) if match else None


def _methods(obj: Any) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    if obj is None:
        return result
    for attr in dir(obj):
        if attr.startswith("_"):
            continue
        try:
            member = getattr(obj, attr)
            if callable(member):
                result[attr] = {"present": True}
        except Exception as exc:  # noqa: BLE001
            result[attr] = {"present": False, "error": str(exc)}
    return result


def _object_name(obj: Any) -> Optional[str]:
    if obj is None or not hasattr(obj, "GetName"):
        return None
    try:
        name = obj.GetName()
    except Exception:
        return None
    return str(name) if name else None


def _normalize_status(raw: Any) -> str:
    if isinstance(raw, dict):
        raw = raw.get("JobStatus") or raw.get("status") or raw.get("state") or ""
    value = str(raw or "").strip().lower().replace(" ", "_")
    aliases = {
        "complete": "completed", "done": "completed", "success": "completed",
        "succeeded": "completed", "finished": "completed",
        "in_progress": "rendering", "running": "rendering",
        "pending": "queued", "waiting": "queued",
        "failure": "failed", "error": "failed",
        "canceled": "cancelled", "stopped": "cancelled",
    }
    return aliases.get(value, value or "unknown")


def _start_render(project: Any, job_id: str, report: Dict[str, Any]) -> bool:
    """Start a job, recording whether StartRendering accepts a job ID."""
    try:
        ok = project.StartRendering(str(job_id))
        if ok:
            report.setdefault("capabilities", {})["render_start_accepts_job_id"] = True
            return True
    except TypeError:
        pass
    # If the job-specific call was rejected by signature, use the no-arg
    # form only in the disposable probe project.
    try:
        ok = project.StartRendering()
    except Exception:
        return False
    if ok:
        report.setdefault("capabilities", {})["render_start_accepts_job_id"] = False
    return bool(ok)


def _poll_render(project: Any, job_id: str, timeout: float) -> tuple[str, Any]:
    deadline = time.monotonic() + timeout
    last_raw: Any = None
    while time.monotonic() < deadline:
        last_raw = project.GetRenderJobStatus(str(job_id))
        status = _normalize_status(last_raw)
        if status in {"completed", "failed", "cancelled"}:
            return status, last_raw
        time.sleep(1.0)
    return "timeout", last_raw


def run_probe(args: argparse.Namespace) -> tuple[Dict[str, Any], int]:
    report: Dict[str, Any] = {
        "schema_version": 1,
        "status": "FAIL",
        "generated_at": _now(),
        "workstation": {
            "hostname": socket.gethostname(),
            "platform": platform.platform(),
            "python_version": platform.python_version(),
            "python_executable": sys.executable,
        },
        "environment": {
            "RESOLVE_SCRIPT_API": os.environ.get("RESOLVE_SCRIPT_API"),
            "RESOLVE_SCRIPT_LIB": os.environ.get("RESOLVE_SCRIPT_LIB"),
            "PYTHONPATH": os.environ.get("PYTHONPATH"),
        },
        "resolve": {"version": None, "major_version": None, "edition": None, "studio": False},
        "capabilities": {},
        "objects": {},
        "checks": [],
    }
    for name in sorted(REQUIRED_CHECKS):
        _check(report, name, "SKIPPED", "not run")

    python_ok = (3, 10) <= sys.version_info[:2] < (3, 13)
    _check(
        report,
        "python_compatibility",
        "PASS" if python_ok else "FAIL",
        f"Python {platform.python_version()} ({sys.executable})",
    )

    try:
        import DaVinciResolveScript as dvr

        _check(report, "resolve_import", "PASS", "DaVinciResolveScript imported")
    except Exception as exc:  # noqa: BLE001
        _check(
            report,
            "resolve_import",
            "FAIL",
            f"cannot import DaVinciResolveScript: {exc!r}; check RESOLVE_SCRIPT_API, RESOLVE_SCRIPT_LIB, PYTHONPATH",
        )
        return _finish(report, args)

    try:
        resolve = dvr.scriptapp("Resolve")
    except Exception as exc:  # noqa: BLE001
        resolve = None
        _check(report, "resolve_connection", "FAIL", f"scriptapp('Resolve') failed: {exc!r}")
    if resolve is None:
        if next((c for c in report["checks"] if c["name"] == "resolve_connection"), {}).get("status") == "SKIPPED":
            _check(report, "resolve_connection", "FAIL", "Resolve is not running or external scripting is unavailable")
        return _finish(report, args)
    _check(report, "resolve_connection", "PASS", "connected to Resolve")

    version = None
    for method in ("GetVersionString", "GetVersion"):
        if hasattr(resolve, method):
            try:
                version = getattr(resolve, method)()
                break
            except Exception:
                continue
    major = _major_version(version)
    report["resolve"]["version"] = str(version) if version is not None else None
    report["resolve"]["major_version"] = major
    _check(
        report,
        "resolve_version",
        "PASS" if major == 20 else "FAIL",
        f"Resolve version={version!r}, major={major}",
    )

    product = None
    for method in ("GetProductName", "GetProduct"):
        if hasattr(resolve, method):
            try:
                product = getattr(resolve, method)()
                break
            except Exception:
                continue
    studio = bool(product and "studio" in str(product).lower())
    report["resolve"]["edition"] = str(product) if product else None
    report["resolve"]["studio"] = studio
    _check(
        report,
        "resolve_studio",
        "PASS" if studio else "FAIL",
        f"product={product!r}; Studio edition must be positively identified",
    )

    pm = resolve.GetProjectManager() if hasattr(resolve, "GetProjectManager") else None
    if pm is None:
        _check(report, "disposable_project", "FAIL", "GetProjectManager returned None")
        return _finish(report, args)
    previous_project = pm.GetCurrentProject() if hasattr(pm, "GetCurrentProject") else None
    previous_name = _object_name(previous_project)
    report["previous_project"] = previous_name

    project = previous_project
    media_pool = project.GetMediaPool() if project and hasattr(project, "GetMediaPool") else None
    timeline = project.GetCurrentTimeline() if project and hasattr(project, "GetCurrentTimeline") else None
    report["objects"] = {
        "Resolve": _methods(resolve),
        "ProjectManager": _methods(pm),
        "Project": _methods(project),
        "MediaPool": _methods(media_pool),
        "Timeline": _methods(timeline),
    }
    report["capabilities"] = {
        object_name: sorted(
            method for method, detail in methods.items()
            if isinstance(detail, dict) and detail.get("present")
        )
        for object_name, methods in report["objects"].items()
    }

    if args.skip_test_project:
        for name in [
            "disposable_project", "media_import", "otio_timeline_import", "marker",
            "project_save", "drp_backup", "render_queue", "render_cancel",
        ]:
            _check(report, name, "SKIPPED", "disposable project step skipped by operator")
        return _finish(report, args)
    if not args.test_clip or not os.path.isfile(args.test_clip):
        _check(report, "disposable_project", "FAIL", "--test-clip is required and must exist")
        return _finish(report, args)
    if not args.test_otio or not os.path.isfile(args.test_otio):
        _check(report, "otio_timeline_import", "FAIL", "--test-otio is required and must exist")
        return _finish(report, args)

    disposable_name = f"DavanceProbeTest_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    report["disposable_project"] = disposable_name
    try:
        if not hasattr(pm, "CreateProject"):
            raise RuntimeError("ProjectManager.CreateProject not available")
        project = pm.CreateProject(disposable_name)
        if project is None or _object_name(project) != disposable_name:
            raise RuntimeError("CreateProject did not create/activate the disposable project")
        _check(report, "disposable_project", "PASS", disposable_name)

        media_pool = project.GetMediaPool() if hasattr(project, "GetMediaPool") else None
        if media_pool is None or not hasattr(media_pool, "AddClipsToMediaPool"):
            raise RuntimeError("MediaPool.AddClipsToMediaPool not available")
        clips = media_pool.AddClipsToMediaPool([args.test_clip])
        if not clips:
            raise RuntimeError("AddClipsToMediaPool returned no clips")
        clip_count = len(clips) if isinstance(clips, (list, tuple)) else 1
        _check(report, "media_import", "PASS", f"imported {clip_count} clip(s)", {"clip_count": clip_count})

        if not hasattr(project, "ImportOTIO"):
            raise RuntimeError("Project.ImportOTIO not available")
        timeline_name = f"{disposable_name}_timeline"
        timeline = project.ImportOTIO(args.test_otio, timeline_name)
        if timeline is None:
            raise RuntimeError("ImportOTIO returned None")
        current_timeline = project.GetCurrentTimeline() if hasattr(project, "GetCurrentTimeline") else timeline
        actual_timeline = _object_name(current_timeline) or _object_name(timeline)
        if actual_timeline != timeline_name:
            raise RuntimeError(f"OTIO timeline identity mismatch: {actual_timeline!r} != {timeline_name!r}")
        _check(report, "otio_timeline_import", "PASS", timeline_name)
        timeline = current_timeline or timeline

        # Refresh capability inventory from disposable project objects.
        report["objects"]["Project"] = _methods(project)
        report["objects"]["MediaPool"] = _methods(media_pool)
        report["objects"]["Timeline"] = _methods(timeline)
        for object_name in ("Project", "MediaPool", "Timeline"):
            report["capabilities"][object_name] = sorted(
                method for method, detail in report["objects"][object_name].items()
                if isinstance(detail, dict) and detail.get("present")
            )

        if not hasattr(timeline, "AddMarker") or not timeline.AddMarker(0, "Blue", "DavanceProbeMarker", "acceptance probe", 1):
            raise RuntimeError("Timeline.AddMarker failed")
        markers = timeline.GetMarkers() if hasattr(timeline, "GetMarkers") else None
        marker_found = False
        if isinstance(markers, dict):
            marker_found = any(
                isinstance(marker, dict) and marker.get("name") == "DavanceProbeMarker"
                for marker in markers.values()
            )
        if not marker_found:
            raise RuntimeError("marker read-back verification failed")
        _check(report, "marker", "PASS", "DavanceProbeMarker read back")

        if not hasattr(pm, "SaveProject") or not pm.SaveProject():
            raise RuntimeError("SaveProject failed")
        _check(report, "project_save", "PASS", "disposable project saved")

        archive_folder = Path(args.archive_folder or ".").expanduser()
        archive_folder.mkdir(parents=True, exist_ok=True)
        drp_path = archive_folder / f"{disposable_name}.drp"
        if not hasattr(project, "ExportProject") or not project.ExportProject(str(drp_path), withMedia=False):
            raise RuntimeError("ExportProject failed")
        if not drp_path.is_file() or drp_path.stat().st_size <= 0:
            raise RuntimeError("exported .drp is missing or empty")
        _check(report, "drp_backup", "PASS", str(drp_path), {"size": drp_path.stat().st_size})

        _run_render_checks(report, project, args, disposable_name)
    except Exception as exc:  # noqa: BLE001
        # Mark the first still-skipped required disposable check as failed;
        # later checks remain skipped and therefore cannot pass acceptance.
        for name in [
            "disposable_project", "media_import", "otio_timeline_import", "marker",
            "project_save", "drp_backup", "render_queue", "render_cancel",
        ]:
            check = next((item for item in report["checks"] if item["name"] == name), None)
            if check and check["status"] == "SKIPPED":
                _check(report, name, "FAIL", repr(exc))
                break
    finally:
        # Restore the operator's previous project where possible. The
        # disposable project is intentionally not deleted.
        try:
            if previous_name and previous_name != disposable_name and hasattr(pm, "OpenProject"):
                restored = bool(pm.OpenProject(previous_name))
                report["previous_project_restored"] = restored
            else:
                report["previous_project_restored"] = previous_name is None
        except Exception as exc:  # noqa: BLE001
            report["previous_project_restored"] = False
            report["restore_error"] = repr(exc)
    return _finish(report, args)


def _run_render_checks(
    report: Dict[str, Any],
    project: Any,
    args: argparse.Namespace,
    disposable_name: str,
) -> None:
    render_dir = Path(args.render_dir or ".").expanduser() / "davance_probe_render"
    render_dir.mkdir(parents=True, exist_ok=True)
    settings: Dict[str, Any] = {
        "MarkIn": 0,
        "MarkOut": 0,
        "TargetDir": str(render_dir),
        "CustomName": "davance_probe_render",
        "VideoCodec": "H.264",
        "AudioCodec": "AAC",
        "FormatWidth": 640,
        "FormatHeight": 360,
        "FrameRate": 30,
    }
    if args.render_settings_json:
        settings.update(json.loads(Path(args.render_settings_json).read_text(encoding="utf-8")))
        settings["TargetDir"] = str(render_dir)
        settings["CustomName"] = "davance_probe_render"
    if not hasattr(project, "AddRenderJob"):
        raise RuntimeError("Project.AddRenderJob not available")
    job_id = project.AddRenderJob(settings)
    if job_id in (None, "", False):
        raise RuntimeError("AddRenderJob returned no job ID")
    if not _start_render(project, str(job_id), report):
        raise RuntimeError("StartRendering failed")
    status, raw = _poll_render(project, str(job_id), args.render_timeout)
    outputs = [path for path in render_dir.glob("davance_probe_render*") if path.is_file() and path.stat().st_size > 0]
    if status != "completed" or not outputs:
        raise RuntimeError(f"render queue verification failed: status={status}, raw={raw!r}, outputs={outputs}")
    _check(
        report,
        "render_queue",
        "PASS",
        f"job {job_id} completed",
        {"job_id": str(job_id), "output": str(outputs[0]), "size": outputs[0].stat().st_size},
    )

    # Cancellation check on a second disposable job.
    cancel_settings = dict(settings)
    cancel_settings["CustomName"] = "davance_probe_cancel"
    cancel_job = project.AddRenderJob(cancel_settings)
    if cancel_job in (None, "", False):
        raise RuntimeError("AddRenderJob for cancellation returned no job ID")
    if not _start_render(project, str(cancel_job), report):
        raise RuntimeError("StartRendering for cancellation failed")
    if not hasattr(project, "StopRendering") or not project.StopRendering():
        raise RuntimeError("StopRendering failed")
    cancel_status, cancel_raw = _poll_render(project, str(cancel_job), min(args.render_timeout, 30.0))
    if cancel_status not in {"cancelled", "failed"}:
        # Some Resolve builds report a stopped job as completed if it was
        # already finished; that does not prove cancellation.
        raise RuntimeError(f"render cancellation not confirmed: status={cancel_status}, raw={cancel_raw!r}")
    _check(report, "render_cancel", "PASS", f"job {cancel_job} stopped", {"job_id": str(cancel_job)})


def _finish(report: Dict[str, Any], args: argparse.Namespace) -> tuple[Dict[str, Any], int]:
    errors = validate_verified_report({**report, "status": "PASS"})
    # validate_verified_report checks status separately; use check/capability
    # errors to decide the real status.
    report["validation_errors"] = errors
    report["status"] = "PASS" if not errors else "FAIL"
    report_path = Path(args.report).expanduser()
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    if args.summary:
        summary_path = Path(args.summary).expanduser()
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            "# DAVANCE Resolve Workstation Acceptance",
            "",
            f"Status: **{report['status']}**",
            f"Generated: {report['generated_at']}",
            f"Resolve: {report['resolve'].get('version')} ({report['resolve'].get('edition')})",
            "",
            "## Checks",
            "",
        ]
        for check in report["checks"]:
            lines.append(f"- {check['name']}: **{check['status']}** — {check.get('detail', '')}")
        if errors:
            lines.extend(["", "## Validation errors", ""] + [f"- {error}" for error in errors])
        summary_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if report["status"] == "PASS":
        output_path = Path(args.output).expanduser()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        print(f"PASS: wrote verified report to {output_path}")
        print(f"Acceptance report: {report_path}")
        return report, 0
    print("FAIL: Resolve workstation acceptance did not pass; verified file was not written.", file=sys.stderr)
    for error in errors:
        print(f"  - {error}", file=sys.stderr)
    print(f"Acceptance report: {report_path}", file=sys.stderr)
    return report, 2


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Verify Resolve Studio 20 workstation acceptance.")
    parser.add_argument("--test-clip", default=None, help="Short disposable test clip.")
    parser.add_argument("--test-otio", default=None, help="OTIO timeline referencing the test clip.")
    parser.add_argument("--skip-test-project", action="store_true", help="Diagnostics only; cannot pass acceptance.")
    parser.add_argument("--output", default="RESOLVE_API_VERIFIED.json", help="Verified report path, written only on PASS.")
    parser.add_argument("--report", default="RESOLVE_ACCEPTANCE_REPORT.json", help="Structured acceptance report path.")
    parser.add_argument("--summary", default="RESOLVE_ACCEPTANCE_REPORT.md", help="Human-readable summary path.")
    parser.add_argument("--archive-folder", default="14_Archive", help="Folder for disposable .drp export.")
    parser.add_argument("--render-dir", default=".", help="Parent folder for disposable render output.")
    parser.add_argument("--render-settings-json", default=None, help="Optional JSON file with Resolve render settings.")
    parser.add_argument("--render-timeout", type=float, default=300.0, help="Seconds to wait for disposable render.")
    args = parser.parse_args(argv)
    print("=== DAVANCE Resolve Studio 20 workstation acceptance ===")
    _, code = run_probe(args)
    return code


if __name__ == "__main__":
    sys.exit(main())
