"""Verified production render lifecycle.

Mock rendering and Resolve rendering are explicitly separate modes. A
render row becomes COMPLETED only after the output file exists, FFprobe
metadata has been extracted from that file, and its SHA-256 has been
calculated. Production Resolve rendering waits for exact command
acknowledgements, persists the Resolve job ID before starting it, polls
normalized status, and never blindly retries an ambiguous add/start.
"""

from __future__ import annotations

import hashlib
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from loguru import logger
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.agents.input_builder import AgentInputValidationError, build_agent_input
from app.config import get_settings
from app.db.base import SessionLocal
from app.db.models import Event, Project, ProjectAsset, Render, RenderStatus, RightsState, Task
from app.render.mock_renderer import Segment, mock_render
from app.render.presets import get_preset, make_filename, render_settings
from app.workflow.stages import WorkflowStage
from app.workflow.states import TaskStatus


class RenderDispatchError(ValueError):
    """Render inputs or approval/rights gates do not permit dispatch."""


class RenderLifecycleError(RuntimeError):
    """A render failed, timed out, was cancelled, or needs reconciliation."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def render_mode() -> str:
    settings = get_settings()
    if settings.RENDER_MODE in {"mock", "resolve"}:
        return settings.RENDER_MODE
    return "resolve" if settings.APP_ENV == "production" else "mock"


def _is_within(path: str, root: str) -> bool:
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except (OSError, ValueError):
        return False


def _session_factory_for(db: Session) -> Callable[[], Session]:
    if db.bind is not None:
        return sessionmaker(bind=db.bind, autoflush=False, autocommit=False)
    return SessionLocal


def _validate_dispatch(
    db: Session,
    *,
    task: Optional[Task],
    project: Project,
    mode: str,
    exports_root: Optional[str],
    source_clip_path: Optional[str],
    produce_corrupt: bool,
    produce_zero_frames: bool,
) -> tuple[Dict[str, Any], str, Optional[str]]:
    """Validate gates/rights/paths and return input, exports root, source."""
    if produce_corrupt or produce_zero_frames:
        if mode != "mock" or get_settings().APP_ENV == "production":
            raise RenderDispatchError("corrupt/zero-frame render flags are test-only")
    if task is not None:
        if task.project_id != project.id:
            raise RenderDispatchError("render task does not belong to project")
        if task.stage != int(WorkflowStage.RENDER):
            raise RenderDispatchError("render dispatch requires the stage 15 render task")
        if task.status not in {TaskStatus.RUNNING, TaskStatus.QUEUED}:
            raise RenderDispatchError(f"render task is {task.status.value}, not dispatchable")

    input_data: Dict[str, Any] = {}
    validation_task = task
    if validation_task is None and mode == "resolve":
        validation_task = (
            db.query(Task)
            .filter(
                Task.project_id == project.id,
                Task.stage == int(WorkflowStage.RENDER),
            )
            .order_by(Task.created_at.desc(), Task.id.desc())
            .first()
        )
        if validation_task is None:
            raise RenderDispatchError("production render requires a stage 15 workflow task")
        if validation_task.status not in {TaskStatus.RUNNING, TaskStatus.QUEUED}:
            raise RenderDispatchError(
                f"stage 15 render task is {validation_task.status.value}, not dispatchable"
            )

    if validation_task is not None:
        try:
            input_data = build_agent_input(db, validation_task)
        except AgentInputValidationError as exc:
            raise RenderDispatchError(str(exc)) from exc

        rights_report = input_data.get("rights_report") or []
        rights_states = {
            str(item.get("rights_state", "")).upper()
            for item in rights_report
            if isinstance(item, dict)
        }
        if not rights_states.issubset({"CLEARED", "CLEARED_WITH_ATTRIBUTION"}):
            raise RenderDispatchError(
                f"rights are not cleared for render: {sorted(rights_states)}"
            )
        original_folders = {"02_Raw_Footage", "03_Audio", "04_Images", "05_Stock_Media", "06_AI_Assets"}
        blocked_assets = [
            asset.get("file_path")
            for asset in input_data.get("asset_inventory", [])
            if asset.get("folder") in original_folders
            and str(asset.get("rights_state", "")).upper() in {"PENDING", "BLOCKED"}
            and not asset.get("is_proxy")
        ]
        if blocked_assets:
            raise RenderDispatchError(f"assets are not rights-cleared: {blocked_assets[:5]}")

        pre_qc = input_data.get("pre_render_qc") or {}
        if pre_qc.get("qc_status") not in {"PASS", "PASS_WITH_WARNINGS"}:
            raise RenderDispatchError("pre-render QC has not passed")
        if pre_qc.get("delivery_readiness") == "NOT_READY":
            raise RenderDispatchError("pre-render QC delivery readiness is NOT_READY")
        for key in ("editing_plan", "color_plan", "fusion_plan", "audio_plan"):
            if not input_data.get(key):
                raise RenderDispatchError(f"missing approved {key}")

    elif source_clip_path is None:
        # A manual dispatch has no render task, so nothing above has checked
        # the project's rights. The project's footage needs the same clearance.
        uncleared = (
            db.query(ProjectAsset)
            .filter(
                ProjectAsset.project_id == project.id,
                ProjectAsset.is_proxy.is_(False),
                ProjectAsset.rights_state.in_([RightsState.PENDING, RightsState.BLOCKED]),
            )
            .order_by(ProjectAsset.id.asc())
            .all()
        )
        if uncleared:
            names = ", ".join(os.path.basename(a.file_path.replace("\\", "/")) for a in uncleared[:5])
            raise RenderDispatchError(f"rights are not cleared for render: {names}")

    if exports_root is None:
        exports_root = input_data.get("exports_root")
    if mode == "resolve":
        if not project.root_path:
            raise RenderDispatchError("production render requires project_root")
        expected_exports = os.path.join(project.root_path, "09_Exports")
        if not exports_root:
            exports_root = expected_exports
        if not _is_within(exports_root, expected_exports):
            raise RenderDispatchError("exports_root must be inside the project 09_Exports folder")
        if source_clip_path:
            raise RenderDispatchError("production render does not accept an arbitrary source path")
    elif not exports_root:
        exports_root = "/tmp/davance_exports"

    source = source_clip_path
    if mode == "mock" and not source:
        for item in input_data.get("media_inventory", []):
            candidate = item.get("file_path") if isinstance(item, dict) else None
            if candidate and os.path.isfile(candidate):
                source = candidate
                break
        if not source:
            asset = (
                db.query(ProjectAsset)
                .filter(
                    ProjectAsset.project_id == project.id,
                    ProjectAsset.folder == "02_Raw_Footage",
                )
                .order_by(ProjectAsset.id.asc())
                .first()
            )
            source = asset.file_path if asset else None
        if not source or not os.path.isfile(source):
            raise RenderDispatchError("no source clip available for mock render")
    if mode == "mock" and source and not os.path.isfile(source):
        raise RenderDispatchError(f"mock render source does not exist: {source}")
    return input_data, str(exports_root), source


EDIT_KINDS = ("main", "highlight", "short")


def render_kind(render: Render) -> str:
    """main, highlight or short. The cut is the last part of the render's idempotency key (main has none)."""
    tail = str(render.idempotency_key or "").rsplit(":", 1)[-1]
    return tail if tail in EDIT_KINDS[1:] else "main"


def main_renders(query: Any) -> Any:
    """Leave out the highlight and short renders: delivery, QC and publishing work on the main edit."""
    return query.filter(~Render.idempotency_key.like("%:highlight"), ~Render.idempotency_key.like("%:short"))


def _kind_shots(input_data: Dict[str, Any], kind: str) -> List[Dict[str, Any]]:
    """The shots of one cut: the plan's shot list for the main edit, the edit's picture track for the others."""
    if kind == "main":
        return (input_data.get("editing_plan") or {}).get("shots") or []
    edit = ((input_data.get("editing_plan") or {}).get("editing_blueprint") or {}).get("edit") or {}
    return [
        {"shot_id": f"{kind}-{n:03d}", "source_file_id": e.get("source_file_id"),
         "in_point_seconds": e.get("in"), "out_point_seconds": e.get("out")}
        for n, e in enumerate(((edit.get(kind) or {}).get("tracks") or {}).get("V1") or [], start=1)
    ]


def finishing_for(input_data: Dict[str, Any], kind: str = "main") -> Dict[str, Any]:
    """The approved finished sound and the graphics of one cut, as files that exist."""
    audio = input_data.get("audio_plan") or {}
    mix = ((audio.get("mixes") or {}).get(kind) or {}).get("mix_path")
    overlays = [
        g for g in ((input_data.get("fusion_plan") or {}).get("graphics") or {}).get(kind) or []
        if isinstance(g, dict) and g.get("png") and os.path.isfile(g["png"])
    ]
    overlays += [
        c for c in ((audio.get("subtitles") or {}).get(kind) or {}).get("burn_cards") or []
        if isinstance(c, dict) and c.get("png") and os.path.isfile(c["png"])
    ]
    return {"mix_path": mix if mix and os.path.isfile(mix) else None, "overlays": overlays}


def _planned_segments(input_data: Dict[str, Any], kind: str = "main") -> Optional[List[Segment]]:
    """The approved shot list as render segments, or None when there is no plan."""
    shots = _kind_shots(input_data, kind)
    if not shots:
        return None
    paths = {
        item.get("sha256"): item.get("file_path")
        for item in input_data.get("media_inventory", [])
        if isinstance(item, dict)
    }
    plan = (input_data.get("audio_plan") or {}).get("audio_editing_plan") or {}
    cleaned = {
        item.get("source_path"): item.get("processed_path")
        for item in plan.get("processed_audio_files") or []
        if item.get("processed_path") and os.path.isfile(item["processed_path"])
    }
    segments = []
    for shot in shots:
        path = paths.get(shot.get("source_file_id"))
        if not path or not os.path.isfile(path):
            raise RenderDispatchError(f"shot {shot.get('shot_id')} refers to footage that is missing: {path}")
        segments.append(Segment(
            path=path,
            start=float(shot["in_point_seconds"]),
            end=float(shot["out_point_seconds"]),
            audio_path=cleaned.get(path),
        ))
    return segments


def _existing_render(db: Session, idempotency_key: str) -> Optional[Render]:
    return (
        db.query(Render)
        .filter(Render.idempotency_key == idempotency_key)
        .order_by(Render.id.desc())
        .first()
    )


def _create_render_record(
    db: Session,
    *,
    task: Optional[Task],
    project: Project,
    preset_name: str,
    exports_root: str,
    idempotency_key: str,
    approved_artifact_refs: Dict[str, Any],
) -> tuple[Render, bool]:
    """Create a versioned render row; return (row, already_existed)."""
    existing = _existing_render(db, idempotency_key)
    if existing is not None and existing.status not in {
        RenderStatus.FAILED,
        RenderStatus.CANCELLED,
    }:
        return existing, True

    effective_key = idempotency_key
    if existing is not None:
        # A verified failed/cancelled attempt may be retried as a new
        # version. Active/completed/needs-review renders are returned above
        # so duplicate commands cannot create duplicate exports.
        retry = 2
        while _existing_render(db, f"{idempotency_key}:retry{retry}") is not None:
            retry += 1
        effective_key = f"{idempotency_key}:retry{retry}"

    output_dir = os.path.join(exports_root, project.slug)
    for _attempt in range(20):
        latest = (
            db.query(Render.version)
            .filter(Render.project_id == project.id, Render.preset == preset_name)
            .order_by(Render.version.desc())
            .first()
        )
        version = int(latest[0]) + 1 if latest else 1
        filename = make_filename(project.slug, version, preset_name)
        output_path = os.path.join(output_dir, filename)
        while os.path.exists(output_path):
            version += 1
            filename = make_filename(project.slug, version, preset_name)
            output_path = os.path.join(output_dir, filename)
        row = Render(
            project_id=project.id,
            task_id=task.id if task else None,
            preset=preset_name,
            file_path=output_path,
            filename=filename,
            version=version,
            status=RenderStatus.PENDING,
            idempotency_key=effective_key,
            progress_percent=0.0,
            approved_artifact_refs=approved_artifact_refs or None,
            command_ids={},
        )
        db.add(row)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raced = _existing_render(db, effective_key)
            if raced is not None:
                return raced, True
            continue
        db.refresh(row)
        return row, False
    raise RenderLifecycleError("could not allocate a unique render version")


def _update_render(
    db: Session,
    render_id: int,
    *,
    expected_statuses: Optional[set[RenderStatus]] = None,
    **values: Any,
) -> Optional[Render]:
    values["updated_at"] = _utcnow()
    stmt = update(Render).where(Render.id == render_id)
    if expected_statuses:
        stmt = stmt.where(Render.status.in_(list(expected_statuses)))
    result = db.execute(stmt.values(**values).execution_options(synchronize_session=False))
    if result.rowcount != 1:
        db.rollback()
        return None
    db.commit()
    db.expire_all()
    return db.get(Render, render_id)


def _plan_seconds(input_data: Dict[str, Any], kind: str = "main") -> Optional[float]:
    """Length of the approved edit, or None when there is no shot list."""
    shots = _kind_shots(input_data, kind)
    try:
        total = sum(float(s["out_point_seconds"]) - float(s["in_point_seconds"]) for s in shots)
    except (KeyError, TypeError, ValueError):
        return None
    return total if shots and total > 0 else None


def _verify_output_file(
    file_path: str, preset_name: str, expected_seconds: Optional[float] = None
) -> Dict[str, Any]:
    """Extract measured metadata and SHA-256 from the actual output file.

    With expected_seconds, the length must match the approved edit within
    three frames or 1%, whichever is larger.
    """
    preset = get_preset(preset_name)
    if not os.path.isfile(file_path):
        raise RenderLifecycleError(f"render output does not exist: {file_path}")
    first = os.stat(file_path)
    if first.st_size <= 0:
        raise RenderLifecycleError("render output is empty")
    # Resolve may still be flushing when it first reports completion. A
    # short stability check prevents hashing a partial file.
    time.sleep(0.2)
    second = os.stat(file_path)
    if first.st_size != second.st_size or first.st_mtime_ns != second.st_mtime_ns:
        raise RenderLifecycleError("render output is still changing; verification deferred")

    from app.media.engine import _run_ffprobe

    probe = _run_ffprobe(file_path)
    fmt = probe.get("format", {})
    streams = probe.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video is None:
        raise RenderLifecycleError("render output has no video stream")
    duration = float(fmt.get("duration") or video.get("duration") or 0.0)
    width = int(video.get("width") or 0)
    height = int(video.get("height") or 0)
    fps = 0.0
    rate = str(video.get("r_frame_rate") or video.get("avg_frame_rate") or "0/1")
    try:
        numerator, denominator = rate.split("/", 1)
        fps = float(numerator) / float(denominator) if float(denominator) else 0.0
    except (ValueError, ZeroDivisionError):
        fps = 0.0
    codec = str(video.get("codec_name") or "")
    if duration <= 0 or width <= 0 or height <= 0 or fps <= 0 or not codec:
        raise RenderLifecycleError("render output metadata is incomplete")
    if width != preset.width or height != preset.height:
        raise RenderLifecycleError(
            f"render dimensions {width}x{height} do not match preset {preset.width}x{preset.height}"
        )
    if abs(fps - preset.fps) > 0.5:
        raise RenderLifecycleError(f"render fps {fps} does not match preset {preset.fps}")
    if expected_seconds:
        tolerance = max(3.0 / preset.fps, 0.01 * expected_seconds)
        if abs(duration - expected_seconds) > tolerance:
            raise RenderLifecycleError(
                f"render is {duration:.2f} s long but the approved edit is {expected_seconds:.2f} s "
                f"(allowed difference {tolerance:.2f} s)"
            )

    digest = hashlib.sha256()
    size = 0
    with open(file_path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    if size <= 0:
        raise RenderLifecycleError("render output is empty")
    return {
        "sha256": digest.hexdigest(),
        "size": size,
        "duration_seconds": duration,
        "codec": codec,
        "width": width,
        "height": height,
        "fps": fps,
    }


def _complete_render(db: Session, render: Render, expected_seconds: Optional[float] = None) -> Render:
    metadata = _verify_output_file(render.file_path, render.preset, expected_seconds)
    completed = _update_render(
        db,
        render.id,
        expected_statuses={
            RenderStatus.PENDING,
            RenderStatus.QUEUED,
            RenderStatus.ADDING_JOB,
            RenderStatus.QUEUED_IN_RESOLVE,
            RenderStatus.RENDERING,
            RenderStatus.VERIFYING,
        },
        status=RenderStatus.COMPLETED,
        progress_percent=100.0,
        error=None,
        completed_at=_utcnow(),
        **metadata,
    )
    if completed is None:
        raise RenderLifecycleError("render state changed before verified completion")
    return completed


def _fail_render(
    db: Session,
    render: Render,
    status: RenderStatus,
    error: str,
) -> Render:
    updated = _update_render(
        db,
        render.id,
        status=status,
        error=error,
        cancelled_at=_utcnow() if status == RenderStatus.CANCELLED else render.cancelled_at,
    )
    return updated or render


def _result_value(result: Any) -> Dict[str, Any]:
    value = getattr(result, "value", None)
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        return {"status": value}
    if value is not None:
        return {"job_id": str(value)}
    return {}


def _extract_job_id(result: Any) -> Optional[str]:
    value = _result_value(result)
    for key in ("job_id", "resolve_job_id", "id"):
        if value.get(key) not in (None, ""):
            return str(value[key])
    return None


def _normalize_status(result: Any) -> tuple[str, Optional[float], Optional[str]]:
    value = _result_value(result)
    raw = str(value.get("status") or value.get("state") or "").strip().lower()
    progress = value.get("progress_percent", value.get("progress"))
    try:
        progress_value = float(progress) if progress is not None else None
    except (TypeError, ValueError):
        progress_value = None
    if progress_value is not None:
        progress_value = max(0.0, min(100.0, progress_value))
    error = value.get("error") or getattr(result, "error", None)
    if raw in {"completed", "complete", "done", "success", "succeeded", "finished"}:
        return "completed", 100.0, error
    if raw in {"failed", "failure", "error"}:
        return "failed", progress_value, error or "Resolve render failed"
    if raw in {"cancelled", "canceled", "stopped"}:
        return "cancelled", progress_value, error
    if raw in {"queued", "pending", "waiting"}:
        return "queued", progress_value or 0.0, error
    if raw in {"rendering", "running", "in_progress", "in progress"}:
        return "rendering", progress_value, error
    return "unknown", progress_value, error


def _command_ids(render: Render, key: str, command_id: str) -> Dict[str, Any]:
    ids = dict(render.command_ids or {})
    ids[key] = command_id
    return ids


def _dispatch_mock(
    db: Session,
    render: Render,
    *,
    source_clip_path: str,
    produce_corrupt: bool,
    produce_zero_frames: bool,
    segments: Optional[List[Segment]] = None,
    fill: bool = False,
    finishing: Optional[Dict[str, Any]] = None,
) -> Render:
    render = _update_render(
        db,
        render.id,
        status=RenderStatus.RENDERING,
        started_at=_utcnow(),
        progress_percent=0.0,
        error=None,
    ) or render
    try:
        result = mock_render(
            source_clip_path=source_clip_path,
            output_dir=os.path.dirname(render.file_path),
            filename=render.filename,
            preset_name=render.preset,
            produce_corrupt=produce_corrupt,
            produce_zero_frames=produce_zero_frames,
            segments=segments,
            fill=fill,
            mix_path=(finishing or {}).get("mix_path"),
            overlays=(finishing or {}).get("overlays"),
        )
    except Exception as exc:  # noqa: BLE001
        failed = _fail_render(db, render, RenderStatus.FAILED, f"mock render failed: {exc!r}")
        raise RenderLifecycleError(failed.error or "mock render failed") from exc
    if result.error:
        # Preserve the intentionally corrupt/zero-frame file for QC drills,
        # but never mark it as a completed render.
        size = os.path.getsize(render.file_path) if os.path.isfile(render.file_path) else None
        return _update_render(
            db,
            render.id,
            status=RenderStatus.FAILED,
            error=result.error,
            size=size,
            sha256=None,
            progress_percent=0.0,
        ) or render
    try:
        verifying = _update_render(
            db, render.id, status=RenderStatus.VERIFYING, progress_percent=99.0
        ) or render
        expected = sum(seg.end - seg.start for seg in segments) if segments else None
        return _complete_render(db, verifying, expected)
    except Exception as exc:  # noqa: BLE001
        db.expire_all()
        current = db.get(Render, render.id)
        if current is not None and current.status == RenderStatus.CANCEL_REQUESTED:
            cancelled = _fail_render(db, current, RenderStatus.CANCELLED, "render cancelled")
            raise RenderLifecycleError(cancelled.error or "render cancelled") from exc
        failed = _fail_render(db, render, RenderStatus.FAILED, str(exc))
        raise RenderLifecycleError(failed.error or "mock render verification failed") from exc


def _conform_in_resolve(
    db: Session,
    render: Render,
    *,
    controller: Any,
    task: Optional[Task],
    project: Project,
    input_data: Dict[str, Any],
    base_payload: Dict[str, Any],
    kind: str = "main",
) -> Render:
    """Send the conform commands one by one; stop the render on any real failure.

    A feature the workstation probe did not pass comes back as "unsupported"
    with the manual step to do instead; that is recorded and the render goes on.
    """
    from app.resolve.client import new_command
    from app.resolve.conform import build_conform_plan

    settings = get_settings()
    plan = build_conform_plan(input_data, project.name, settings.LUT_LIBRARY_DIR, kind=kind)
    summary: Dict[str, Any] = {"steps": {}, "manual_steps": list(plan.manual_steps)}
    for step in plan.steps:
        command = new_command(step.command, **base_payload, **step.payload)
        command_id = controller.enqueue(
            command,
            project_id=project.id,
            critical=True,
            task_id=task.id if task else render.task_id,
            render_id=render.id,
            idempotency_key=f"{render.idempotency_key}:conform:{step.name}",
        )
        ids = _command_ids(render, f"conform_{step.name}", command_id)
        render = _update_render(db, render.id, command_ids=ids) or render
        try:
            result = controller.wait_result(
                command_id,
                timeout_seconds=settings.RENDER_COMMAND_ACK_TIMEOUT_SECONDS,
                poll_interval_seconds=min(1.0, settings.RENDER_STATUS_POLL_INTERVAL_SECONDS),
                description=f"{step.command} acknowledgement",
            )
        except TimeoutError as exc:
            failed = _fail_render(db, render, RenderStatus.NEEDS_REVIEW, f"conform {step.name}: {exc}")
            raise RenderLifecycleError(failed.error or str(exc)) from exc
        value = _result_value(result)
        if result.ok:
            summary["steps"][step.name] = "done"
            continue
        error = result.error or f"{step.command} failed"
        if error.startswith("unsupported:"):
            summary["steps"][step.name] = "manual"
            summary["manual_steps"].extend(value.get("manual_steps") or [error])
            continue
        summary["steps"][step.name] = "failed"
        ids = dict(render.command_ids or {})
        ids["conform"] = summary
        render = _update_render(db, render.id, command_ids=ids) or render
        ambiguous = "lease expired" in error.lower() or "not-connected" in error.lower()
        failed = _fail_render(
            db, render, RenderStatus.NEEDS_REVIEW if ambiguous else RenderStatus.FAILED,
            f"conform {step.name} ({step.command}) failed in Resolve: {error}",
        )
        raise RenderLifecycleError(failed.error or error)
    if summary["manual_steps"]:
        summary["confirmed_by_retry"] = _manual_steps_confirmed(db, render, summary["manual_steps"])
    ids = dict(render.command_ids or {})
    ids["conform"] = summary
    render = _update_render(db, render.id, command_ids=ids) or render
    if summary["manual_steps"] and not summary["confirmed_by_retry"]:
        # Rendering now would leave out work the owner approved: stop and say what to do by hand.
        steps = "\n".join(f"{n}. {step}" for n, step in enumerate(summary["manual_steps"], 1))
        db.add(Event(
            project_id=project.id,
            task_id=task.id if task else render.task_id,
            event_type="resolve_manual_steps",
            by="worker",
            reason=steps,
        ))
        db.commit()
        failed = _fail_render(db, render, RenderStatus.FAILED, f"{MANUAL_STEPS_PREFIX}\n{steps}\n{MANUAL_STEPS_SUFFIX}")
        raise RenderLifecycleError(failed.error or MANUAL_STEPS_PREFIX)
    return render


MANUAL_STEPS_PREFIX = "Manual steps needed in Resolve before this render:"
MANUAL_STEPS_SUFFIX = "Do them in Resolve, then press Try again on the Render step; nothing was rendered."


def _manual_steps_confirmed(db: Session, render: Render, steps: List[str]) -> bool:
    """True when the last attempt stopped for exactly these steps and the owner has since retried."""
    query = db.query(Render).filter(Render.id != render.id, Render.project_id == render.project_id,
                                    Render.preset == render.preset)
    if render.task_id:
        query = query.filter(Render.task_id == render.task_id)
    previous = query.order_by(Render.id.desc()).first()
    if previous is None or previous.status != RenderStatus.FAILED:
        return False
    if not (previous.error or "").startswith(MANUAL_STEPS_PREFIX):
        return False
    return ((previous.command_ids or {}).get("conform") or {}).get("manual_steps") == steps


def _open_timeline(db: Session, render: Render, *, controller: Any, task: Optional[Task], project: Project,
                   base_payload: Dict[str, Any], new_command: Callable[..., Any], settings: Any) -> None:
    command_id = controller.enqueue(
        new_command("open_timeline", **base_payload), project_id=project.id, critical=True,
        task_id=task.id if task else render.task_id, render_id=render.id,
        idempotency_key=f"{render.idempotency_key}:open_timeline",
    )
    try:
        result = controller.wait_result(
            command_id, timeout_seconds=settings.RENDER_COMMAND_ACK_TIMEOUT_SECONDS,
            poll_interval_seconds=min(1.0, settings.RENDER_STATUS_POLL_INTERVAL_SECONDS),
            description="open_timeline acknowledgement",
        )
    except TimeoutError as exc:
        failed = _fail_render(db, render, RenderStatus.NEEDS_REVIEW, f"open_timeline: {exc}")
        raise RenderLifecycleError(failed.error or str(exc)) from exc
    if not result.ok:
        failed = _fail_render(db, render, RenderStatus.FAILED,
                              f"could not open timeline {base_payload['timeline_name']}: {result.error}")
        raise RenderLifecycleError(failed.error or "open_timeline failed")


def _dispatch_resolve(
    db: Session,
    render: Render,
    *,
    task: Optional[Task],
    project: Project,
    input_data: Dict[str, Any],
    client: Any = None,
    session_factory: Optional[Callable[[], Session]] = None,
    kind: str = "main",
) -> Render:
    from app.resolve.client import ResolveControllerClient, new_command

    settings = get_settings()
    factory = session_factory or _session_factory_for(db)
    controller = client or ResolveControllerClient(
        db_session_factory=factory,
        controller_token=settings.CONTROLLER_SERVICE_TOKEN,
    )
    preset = get_preset(render.preset)
    timeline = input_data.get("resolve_timeline") or {}
    timeline_name = (
        timeline.get("timeline_name")
        or (timeline.get("final_report") or {}).get("timeline_name")  # where the timeline step stores it
        or timeline.get("name")
        or f"{project.slug}_timeline"
    )
    versioned = {t.get("kind"): t.get("name") for t in (timeline.get("final_report") or {}).get("timelines") or []
                 if isinstance(t, dict)}
    if kind != "main" and not versioned.get(kind):
        failed = _fail_render(db, render, RenderStatus.FAILED, f"no {kind} timeline was made in Resolve")
        raise RenderLifecycleError(failed.error or "no timeline")
    timeline_name = versioned.get(kind) or timeline_name
    base_payload = {
        "project_id": project.id,
        "render_id": render.id,
        "project_name": project.name,
        "expected_project_name": project.name,
        "expected_timeline_name": timeline_name,
        "timeline_name": timeline_name,
        "idempotency_key": render.idempotency_key,
    }

    if versioned:  # several timelines: make this cut's the current one before anything is applied to it
        _open_timeline(db, render, controller=controller, task=task, project=project, base_payload=base_payload,
                       new_command=new_command, settings=settings)

    # 0) Conform: apply the approved colour, title, audio and markers in Resolve first.
    render = _conform_in_resolve(
        db, render, controller=controller, task=task, project=project,
        input_data=input_data, base_payload=base_payload, kind=kind,
    )

    # 1) Add job and wait for its exact acknowledgement/job ID.
    settings_dict = render_settings(preset)
    add_command = new_command(
        "render_add_job",
        **base_payload,
        settings=settings_dict,
        output_path=render.file_path,
        output_dir=os.path.dirname(render.file_path),
        filename=render.filename,
        preset=render.preset,
    )
    add_id = controller.enqueue(
        add_command,
        project_id=project.id,
        critical=True,
        task_id=task.id if task else render.task_id,
        render_id=render.id,
        idempotency_key=f"{render.idempotency_key}:add",
    )
    render = _update_render(
        db,
        render.id,
        status=RenderStatus.ADDING_JOB,
        started_at=render.started_at or _utcnow(),
        command_ids=_command_ids(render, "render_add_job", add_id),
        error=None,
    ) or render
    try:
        add_result = controller.wait_result(
            add_id,
            timeout_seconds=settings.RENDER_COMMAND_ACK_TIMEOUT_SECONDS,
            poll_interval_seconds=min(1.0, settings.RENDER_STATUS_POLL_INTERVAL_SECONDS),
            description="render_add_job acknowledgement",
        )
    except TimeoutError as exc:
        failed = _fail_render(db, render, RenderStatus.NEEDS_REVIEW, str(exc))
        raise RenderLifecycleError(failed.error or str(exc)) from exc
    if not add_result.ok:
        ambiguous = "lease expired" in (add_result.error or "").lower()
        failed = _fail_render(
            db,
            render,
            RenderStatus.NEEDS_REVIEW if ambiguous else RenderStatus.FAILED,
            add_result.error or "render_add_job failed",
        )
        raise RenderLifecycleError(failed.error or "render_add_job failed")
    job_id = _extract_job_id(add_result)
    if not job_id:
        failed = _fail_render(
            db,
            render,
            RenderStatus.NEEDS_REVIEW,
            "render_add_job acknowledged without a Resolve job ID; reconciliation required",
        )
        raise RenderLifecycleError(failed.error or "missing Resolve job ID")
    render = _update_render(
        db,
        render.id,
        status=RenderStatus.QUEUED_IN_RESOLVE,
        resolve_job_id=job_id,
        progress_percent=0.0,
        error=None,
    ) or render
    db.expire_all()
    current = db.get(Render, render.id)
    if current is not None and current.status == RenderStatus.CANCEL_REQUESTED:
        cancelled = cancel_render_lifecycle(
            db, current, client=controller, session_factory=factory
        )
        raise RenderLifecycleError(
            "render cancelled" if cancelled.status == RenderStatus.CANCELLED
            else cancelled.error or "render cancellation needs review"
        )

    # 2) Start exactly that job and wait for acknowledgement.
    start_command = new_command("render_start", **base_payload, job_id=job_id)
    start_id = controller.enqueue(
        start_command,
        project_id=project.id,
        critical=True,
        task_id=task.id if task else render.task_id,
        render_id=render.id,
        idempotency_key=f"{render.idempotency_key}:start",
    )
    render = _update_render(
        db,
        render.id,
        command_ids=_command_ids(render, "render_start", start_id),
    ) or render
    try:
        start_result = controller.wait_result(
            start_id,
            timeout_seconds=settings.RENDER_COMMAND_ACK_TIMEOUT_SECONDS,
            poll_interval_seconds=min(1.0, settings.RENDER_STATUS_POLL_INTERVAL_SECONDS),
            description="render_start acknowledgement",
        )
    except TimeoutError as exc:
        failed = _fail_render(db, render, RenderStatus.NEEDS_REVIEW, str(exc))
        raise RenderLifecycleError(failed.error or str(exc)) from exc
    if not start_result.ok:
        ambiguous = "lease expired" in (start_result.error or "").lower()
        failed = _fail_render(
            db,
            render,
            RenderStatus.NEEDS_REVIEW if ambiguous else RenderStatus.FAILED,
            start_result.error or "render_start failed",
        )
        raise RenderLifecycleError(failed.error or "render_start failed")
    render = _update_render(
        db, render.id, status=RenderStatus.RENDERING, error=None
    ) or render

    # 3) Poll real status. Controller disconnects are tolerated until the
    # render deadline; an ambiguous add/start is never retried above.
    deadline = time.monotonic() + settings.RENDER_TIMEOUT_SECONDS
    status_attempt = 0
    last_status_error: Optional[str] = None
    while time.monotonic() < deadline:
        db.expire_all()
        current = db.get(Render, render.id)
        if current is not None:
            render = current
            if render.status == RenderStatus.CANCELLED:
                raise RenderLifecycleError("render cancelled")
            if render.status == RenderStatus.CANCEL_REQUESTED:
                cancelled = cancel_render_lifecycle(
                    db, render, client=controller, session_factory=factory
                )
                if cancelled.status == RenderStatus.CANCELLED:
                    raise RenderLifecycleError("render cancelled")
                if cancelled.status == RenderStatus.NEEDS_REVIEW:
                    raise RenderLifecycleError(cancelled.error or "render cancellation needs review")

        status_attempt += 1
        status_command = new_command("render_status", **base_payload, job_id=job_id)
        status_id = controller.enqueue(
            status_command,
            project_id=project.id,
            critical=False,
            task_id=task.id if task else render.task_id,
            render_id=render.id,
            idempotency_key=f"{render.idempotency_key}:status:{status_attempt}",
        )
        render = _update_render(
            db,
            render.id,
            command_ids=_command_ids(render, "render_status", status_id),
        ) or render
        remaining = max(0.0, deadline - time.monotonic())
        ack_timeout = min(
            settings.RENDER_COMMAND_ACK_TIMEOUT_SECONDS,
            max(settings.RENDER_STATUS_POLL_INTERVAL_SECONDS * 2, 1.0),
            remaining,
        )
        try:
            status_result = controller.wait_result(
                status_id,
                timeout_seconds=ack_timeout,
                poll_interval_seconds=min(1.0, settings.RENDER_STATUS_POLL_INTERVAL_SECONDS),
                description="render_status acknowledgement",
            )
        except TimeoutError as exc:
            last_status_error = str(exc)
            logger.warning(f"render {render.id} status poll delayed: {exc}")
            time.sleep(min(settings.RENDER_STATUS_POLL_INTERVAL_SECONDS, remaining))
            continue
        if not status_result.ok:
            error = status_result.error or "render_status failed"
            # A missing job, or another (or no) project open after Resolve
            # restarted, is ambiguous: reconcile, never queue a replacement job.
            if any(word in error.lower() for word in ("not found", "unknown job", "no such job", "identity mismatch")):
                failed = _fail_render(
                    db, render, RenderStatus.NEEDS_REVIEW,
                    f"Resolve can no longer confirm render job {job_id} (was Resolve restarted?): {error}. "
                    "Check the Render queue in Resolve; nothing was re-queued.",
                )
                raise RenderLifecycleError(failed.error or error)
            last_status_error = error
            time.sleep(min(settings.RENDER_STATUS_POLL_INTERVAL_SECONDS, remaining))
            continue

        normalized, progress, error = _normalize_status(status_result)
        if normalized == "completed":
            verifying = _update_render(
                db,
                render.id,
                status=RenderStatus.VERIFYING,
                progress_percent=99.0,
                error=None,
            ) or render
            try:
                return _complete_render(db, verifying, _plan_seconds(input_data, kind))
            except Exception as exc:  # noqa: BLE001
                failed = _fail_render(db, verifying, RenderStatus.NEEDS_REVIEW, str(exc))
                raise RenderLifecycleError(failed.error or str(exc)) from exc
        if normalized == "failed":
            failed = _fail_render(db, render, RenderStatus.FAILED, error or "Resolve render failed")
            raise RenderLifecycleError(failed.error or "Resolve render failed")
        if normalized == "cancelled":
            cancelled = _fail_render(db, render, RenderStatus.CANCELLED, error or "Resolve render cancelled")
            raise RenderLifecycleError(cancelled.error or "Resolve render cancelled")
        if normalized in {"queued", "rendering"}:
            render = _update_render(
                db,
                render.id,
                status=(
                    RenderStatus.QUEUED_IN_RESOLVE
                    if normalized == "queued"
                    else RenderStatus.RENDERING
                ),
                progress_percent=progress if progress is not None else render.progress_percent,
                error=None,
            ) or render
        else:
            last_status_error = f"unknown Resolve render status: {_result_value(status_result)!r}"
        time.sleep(min(settings.RENDER_STATUS_POLL_INTERVAL_SECONDS, max(0.0, deadline - time.monotonic())))

    message = "render timed out waiting for confirmed Resolve completion"
    if last_status_error:
        message += f"; last status error: {last_status_error}"
    timed_out = _fail_render(db, render, RenderStatus.TIMED_OUT, message)
    raise RenderLifecycleError(timed_out.error or message)


def dispatch_render(
    db: Session,
    task: Optional[Task],
    project: Project,
    preset_name: str = "youtube_16x9",
    source_clip_path: Optional[str] = None,
    exports_root: Optional[str] = None,
    produce_corrupt: bool = False,
    produce_zero_frames: bool = False,
    *,
    idempotency_key: Optional[str] = None,
    client: Any = None,
    session_factory: Optional[Callable[[], Session]] = None,
    kind: str = "main",
) -> Render:
    """Dispatch and drive one render to a verified terminal state.

    `kind` is the cut: the main edit, or Agent 4's highlight or short, each from its own shots (and in Resolve
    from its own timeline).

    Duplicate dispatch with the same idempotency key returns the existing
    active/completed/needs-review render instead of creating another export.
    """
    get_preset(preset_name)  # validate preset before allocating a version
    mode = render_mode()
    input_data, resolved_exports_root, source = _validate_dispatch(
        db,
        task=task,
        project=project,
        mode=mode,
        exports_root=exports_root,
        source_clip_path=source_clip_path,
        produce_corrupt=produce_corrupt,
        produce_zero_frames=produce_zero_frames,
    )
    if idempotency_key is None:
        artifact_key = task.id if task else "manual"
        input_version = task.input_version if task else "manual"
        idempotency_key = f"render:{project.id}:{artifact_key}:{preset_name}:{input_version}"
        if kind != "main":
            idempotency_key += f":{kind}"
    render, existed = _create_render_record(
        db,
        task=task,
        project=project,
        preset_name=preset_name,
        exports_root=resolved_exports_root,
        idempotency_key=idempotency_key,
        approved_artifact_refs=input_data.get("artifact_sources") or {},
    )
    if existed:
        if render.status == RenderStatus.COMPLETED:
            return render
        raise RenderLifecycleError(
            f"render already exists for idempotency key with status {render.status.value}"
        )
    logger.info(f"dispatching {mode} render {render.id} v{render.version} -> {render.file_path}")
    if mode == "mock":
        assert source is not None
        return _dispatch_mock(
            db,
            render,
            source_clip_path=source,
            produce_corrupt=produce_corrupt,
            produce_zero_frames=produce_zero_frames,
            segments=None if source_clip_path else _planned_segments(input_data, kind),
            fill=kind == "short",  # the short is cropped to fill 9:16, not letterboxed
            finishing=None if source_clip_path else finishing_for(input_data, kind),
        )
    return _dispatch_resolve(
        db,
        render,
        task=task,
        project=project,
        input_data=input_data,
        client=client,
        session_factory=session_factory,
        kind=kind,
    )


def cancel_render_lifecycle(
    db: Session,
    render: Render,
    *,
    client: Any = None,
    session_factory: Optional[Callable[[], Session]] = None,
) -> Render:
    """Request cancellation and confirm it when a Resolve job exists."""
    if render.status in {
        RenderStatus.COMPLETED,
        RenderStatus.FAILED,
        RenderStatus.CANCELLED,
        RenderStatus.TIMED_OUT,
        RenderStatus.NEEDS_REVIEW,
    }:
        return render
    if not render.resolve_job_id:
        if render.status in {RenderStatus.PENDING, RenderStatus.QUEUED}:
            return _fail_render(db, render, RenderStatus.CANCELLED, "cancelled before Resolve job creation")
        return _update_render(
            db,
            render.id,
            status=RenderStatus.CANCEL_REQUESTED,
            cancel_requested_at=render.cancel_requested_at or _utcnow(),
            error="cancellation requested before Resolve job ID was known",
        ) or render

    from app.resolve.client import ResolveControllerClient, new_command

    settings = get_settings()
    factory = session_factory or _session_factory_for(db)
    controller = client or ResolveControllerClient(
        db_session_factory=factory,
        controller_token=settings.CONTROLLER_SERVICE_TOKEN,
    )
    project = db.get(Project, render.project_id)
    command = new_command(
        "render_cancel",
        project_id=render.project_id,
        render_id=render.id,
        project_name=project.name if project else None,
        expected_project_name=project.name if project else None,
        job_id=render.resolve_job_id,
        idempotency_key=render.idempotency_key,
    )
    command_id = controller.enqueue(
        command,
        project_id=render.project_id,
        critical=True,
        task_id=render.task_id,
        render_id=render.id,
        idempotency_key=f"{render.idempotency_key}:cancel",
    )
    requested = _update_render(
        db,
        render.id,
        status=RenderStatus.CANCEL_REQUESTED,
        cancel_requested_at=render.cancel_requested_at or _utcnow(),
        command_ids=_command_ids(render, "render_cancel", command_id),
    ) or render
    try:
        result = controller.wait_result(
            command_id,
            timeout_seconds=settings.RENDER_CANCEL_TIMEOUT_SECONDS,
            poll_interval_seconds=min(1.0, settings.RENDER_STATUS_POLL_INTERVAL_SECONDS),
            description="render_cancel acknowledgement",
        )
    except TimeoutError as exc:
        return _update_render(db, requested.id, error=str(exc)) or requested
    if result.ok:
        return _fail_render(db, requested, RenderStatus.CANCELLED, "render cancelled")
    return _fail_render(
        db,
        requested,
        RenderStatus.NEEDS_REVIEW,
        result.error or "render_cancel was not acknowledged as successful",
    )
