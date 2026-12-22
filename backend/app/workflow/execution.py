"""Stage-aware execution shared by the in-process and HTTP workers.

The workflow stage, not merely the agent ID, determines execution. This
prevents stage 7/15/24 from rerunning generic A01 intake, stage 16 from
rerunning pre-render QC, and stage 23 from regenerating the approved
publishing package.
"""

from __future__ import annotations

import json
import os
import zipfile
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional

from sqlalchemy.orm import Session, sessionmaker

from app.agents import permissions
from app.agents.a07_post_render import A07PostRenderReal
from app.agents.base import AgentRunResult
from app.agents.input_builder import AgentInputValidationError, build_agent_input
from app.agents.schemas import AGENT_OUTPUT_MODELS
from app.agents.synthetic import get_agent
from app.agents.validator import validate_output
from app.config import get_settings
from app.db.base import SessionLocal
from app.db.models import Approval, Project, Publication, PublishStatus, Render, Task
from app.render.dispatcher import (
    RenderDispatchError,
    RenderLifecycleError,
    dispatch_render,
    render_mode,
)
from app.workflow import machine
from app.workflow.stages import WorkflowStage


@dataclass
class ExecutionResult:
    ok: bool
    output_json: Dict[str, Any] = field(default_factory=dict)
    validation_status: str = "VALID"
    error: Optional[str] = None
    error_type: str = "agent_error"
    retryable: bool = True
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0


def _session_factory_for(db: Session) -> Callable[[], Session]:
    if db.bind is not None:
        return sessionmaker(bind=db.bind, autoflush=False, autocommit=False)
    return SessionLocal


def _validate_service_output(agent_id: str, output: Dict[str, Any]) -> ExecutionResult:
    model = AGENT_OUTPUT_MODELS[agent_id]
    try:
        validated = model.model_validate(output).model_dump()
    except Exception as exc:  # noqa: BLE001
        return ExecutionResult(
            ok=False,
            output_json=output,
            validation_status="INVALID",
            error=f"schema_error: {exc!r}",
            error_type="schema_error",
            retryable=False,
        )
    ok, problems = validate_output(validated, agent_id)
    if not ok:
        return ExecutionResult(
            ok=False,
            output_json=validated,
            validation_status="INVALID",
            error=f"source_of_truth: {problems[:3]}",
            error_type="source_of_truth",
            retryable=False,
        )
    return ExecutionResult(ok=True, output_json=validated)


def _agent_result(result: AgentRunResult) -> ExecutionResult:
    if result.ok:
        return ExecutionResult(
            ok=True,
            output_json=result.output_json,
            validation_status=result.validation_status,
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            cost_usd=result.cost_usd,
        )
    error = result.error or "agent failed"
    misconfigured = error.startswith("ai_configuration")
    non_retryable = misconfigured or error.startswith(("schema_error", "source_of_truth"))
    return ExecutionResult(
        ok=False,
        output_json=result.output_json,
        validation_status=result.validation_status,
        error=error,
        error_type="ai_configuration" if misconfigured else "schema_error" if non_retryable else "agent_error",
        retryable=not non_retryable,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        cost_usd=result.cost_usd,
    )


def _execute_resolve_timeline(
    db: Session,
    task: Task,
    input_data: Dict[str, Any],
    *,
    session_factory: Callable[[], Session],
    controller_client: Any = None,
) -> ExecutionResult:
    project = db.get(Project, task.project_id)
    if project is None:
        raise AgentInputValidationError(task, ["project"])
    editing_plan = input_data.get("editing_plan") or {}
    shots = [dict(shot) for shot in editing_plan.get("shots", []) if isinstance(shot, dict)]
    media_by_sha = {
        item.get("sha256"): item.get("file_path")
        for item in input_data.get("media_inventory", [])
        if isinstance(item, dict)
    }
    for shot in shots:
        if not shot.get("source_file_path"):
            shot["source_file_path"] = media_by_sha.get(shot.get("source_file_id"), "")
    timeline_name = f"{project.slug}_timeline"
    resolve_root = input_data.get("resolve_project_root")
    if not resolve_root:
        if render_mode() == "resolve":
            raise AgentInputValidationError(task, ["resolve_project_root"])
        resolve_root = os.path.join("/tmp/davance_resolve_projects", project.slug)
    os.makedirs(resolve_root, exist_ok=True)
    otio_path = os.path.join(resolve_root, f"{project.slug}_timeline.otio")
    from app.media.otio_export import export_blueprint_to_otio

    export_blueprint_to_otio(
        editing_plan.get("editing_blueprint") or {},
        shots,
        otio_path,
        project_name=timeline_name,
        fps=float(input_data.get("brief", {}).get("frame_rate") or 30.0),
    )
    if not os.path.isfile(otio_path) or os.path.getsize(otio_path) <= 0:
        return ExecutionResult(
            ok=False,
            error="OTIO timeline export did not produce a file",
            error_type="resolve_timeline_error",
            retryable=False,
        )

    command_results: Dict[str, Any] = {}
    if render_mode() == "resolve":
        from app.resolve.client import ResolveControllerClient, new_command

        settings = get_settings()
        controller = controller_client or ResolveControllerClient(
            db_session_factory=session_factory,
            controller_token=settings.CONTROLLER_SERVICE_TOKEN,
        )
        base = {
            "project_id": project.id,
            "project_name": project.name,
            "expected_project_name": project.name,
            "expected_timeline_name": timeline_name,
            "timeline_name": timeline_name,
        }

        def run_command(command: str, *, critical: bool = True, **payload: Any):
            cmd = new_command(command, **base, **payload)
            command_id = controller.enqueue(
                cmd,
                project_id=project.id,
                critical=critical,
                task_id=task.id,
                idempotency_key=f"timeline:{task.id}:{command}",
            )
            result = controller.wait_result(
                command_id,
                timeout_seconds=settings.RENDER_COMMAND_ACK_TIMEOUT_SECONDS,
                poll_interval_seconds=min(1.0, settings.RENDER_STATUS_POLL_INTERVAL_SECONDS),
                description=f"{command} acknowledgement",
            )
            command_results[command] = {
                "command_id": command_id,
                "ok": result.ok,
                "value": result.value,
                "error": result.error,
            }
            return result

        # Open the project, or create it: the frame rate can only be set while it is empty.
        fps = float(input_data.get("brief", {}).get("frame_rate") or 30.0)
        opened = run_command(
            "open_project",
            name=project.name,
            create_if_missing=True,
            settings={
                "timelineFrameRate": f"{fps:g}",
                "timelineResolutionWidth": "1920",
                "timelineResolutionHeight": "1080",
            },
        )
        if not opened.ok:
            return ExecutionResult(
                ok=False,
                error=opened.error or "could not open or create the Resolve project",
                error_type="resolve_timeline_error",
                retryable=False,
            )
        media_files = sorted(
            {
                item.get("file_path")
                for item in input_data.get("media_inventory", [])
                if isinstance(item, dict) and item.get("file_path")
            }
        )
        if media_files:
            imported = run_command("import_media", files=media_files)
            if not imported.ok:
                return ExecutionResult(
                    ok=False,
                    error=imported.error or "Resolve media import failed",
                    error_type="resolve_timeline_error",
                    retryable=False,
                )
        imported_otio = run_command("import_otio", otio_path=otio_path)  # timeline_name is in the base payload
        if not imported_otio.ok:
            return ExecutionResult(
                ok=False,
                error=imported_otio.error or "Resolve OTIO timeline import failed",
                error_type="resolve_timeline_error",
                retryable=False,
            )
        saved = run_command("save_project")
        if not saved.ok:
            return ExecutionResult(
                ok=False,
                error=saved.error or "Resolve project save failed",
                error_type="resolve_timeline_error",
                retryable=False,
            )

    output = {
        "agent_id": "A01",
        "schema_version": "0.1.0",
        "summary": f"Resolve timeline prepared for {project.name}.",
        "warnings": [] if render_mode() == "resolve" else ["mock mode: Resolve workstation not contacted"],
        "project_brief": input_data.get("brief"),
        "status_summary": (
            "Resolve timeline imported and saved."
            if render_mode() == "resolve"
            else "OTIO timeline prepared in mock mode; Resolve workstation NOT VERIFIED."
        ),
        "approval_request": None,
        "final_report": {
            "timeline_name": timeline_name,
            "otio_path": otio_path,
            "shot_count": len(shots),
            "mode": render_mode(),
            "resolve_verified": render_mode() == "resolve",
            "commands": command_results,
        },
    }
    return _validate_service_output("A01", output)


def _execute_render(
    db: Session,
    task: Task,
    input_data: Dict[str, Any],
    *,
    session_factory: Callable[[], Session],
    controller_client: Any = None,
) -> ExecutionResult:
    project = db.get(Project, task.project_id)
    if project is None:
        raise AgentInputValidationError(task, ["project"])
    preset = (
        (input_data.get("brief") or {}).get("render_preset")
        or (input_data.get("editing_plan") or {}).get("render_preset")
        or "youtube_16x9"
    )
    render = dispatch_render(
        db,
        task,
        project,
        preset_name=str(preset),
        exports_root=input_data.get("exports_root"),
        client=controller_client,
        session_factory=session_factory,
    )
    if render.status.value != "COMPLETED":
        return ExecutionResult(
            ok=False,
            error=render.error or f"render ended with status {render.status.value}",
            error_type="render_error",
            retryable=False,
        )
    conform = (render.command_ids or {}).get("conform") or {}
    manual_steps = list(conform.get("manual_steps") or [])
    output = {
        "agent_id": "A01",
        "schema_version": "0.1.0",
        "summary": f"Verified render {render.filename} completed.",
        "warnings": [f"done by hand in Resolve: {step}" for step in manual_steps],
        "project_brief": input_data.get("brief"),
        "status_summary": "Render completed and verified; ready for post-render QC.",
        "approval_request": None,
        "final_report": {
            "render_id": render.id,
            "render_status": render.status.value,
            "file_path": render.file_path,
            "filename": render.filename,
            "preset": render.preset,
            "version": render.version,
            "sha256": render.sha256,
            "size": render.size,
            "duration_seconds": render.duration_seconds,
            "codec": render.codec,
            "width": render.width,
            "height": render.height,
            "fps": render.fps,
            "resolve_job_id": render.resolve_job_id,
            "mode": render_mode(),
            "conform": conform.get("steps") or {},
            "manual_steps": manual_steps,
        },
    }
    return _validate_service_output("A01", output)


def _execute_publishing(db: Session, task: Task, input_data: Dict[str, Any]) -> ExecutionResult:
    packages = input_data.get("platform_packages") or []
    manual_path = input_data.get("manual_delivery_path")
    if not packages:
        return ExecutionResult(
            ok=False,
            error="approved platform packages are missing",
            error_type="publishing_error",
            retryable=False,
        )
    if not manual_path or not os.path.isfile(manual_path) or os.path.getsize(manual_path) <= 0:
        return ExecutionResult(
            ok=False,
            error="approved manual delivery ZIP is missing or empty",
            error_type="publishing_error",
            retryable=False,
        )
    publication_ids: Dict[str, int] = {}
    for package in packages:
        if not isinstance(package, dict) or not package.get("platform"):
            continue
        platform = str(package["platform"])
        existing = (
            db.query(Publication)
            .filter(
                Publication.project_id == task.project_id,
                Publication.platform == platform,
                Publication.package_path == manual_path,
            )
            .order_by(Publication.created_at.desc(), Publication.id.desc())
            .first()
        )
        if existing is None:
            existing = Publication(
                project_id=task.project_id,
                platform=platform,
                package_path=manual_path,
                publish_status=PublishStatus.APPROVED,
            )
            db.add(existing)
            db.flush()
        publication_ids[platform] = existing.id
    db.commit()
    output = {
        "agent_id": "A11",
        "schema_version": "0.1.0",
        "summary": "Approved publishing packages are ready for PublisherWorker or manual delivery.",
        "warnings": ["No platform upload was performed by the backend worker."],
        "platform_packages": packages,
        "manual_delivery_path": manual_path,
        "publishing_checklist": {
            "package_approval_pending": False,
            "publish_approval_pending": False,
            "publisher_worker_enabled": False,
            "manual_delivery_ready": True,
            "publication_ids": publication_ids,
        },
    }
    return _validate_service_output("A11", output)


def _execute_final_delivery(db: Session, task: Task, input_data: Dict[str, Any]) -> ExecutionResult:
    project = db.get(Project, task.project_id)
    if project is None:
        raise AgentInputValidationError(task, ["project"])
    reports_root = input_data.get("reports_root")
    if not reports_root:
        raise AgentInputValidationError(task, ["reports_root"])
    os.makedirs(reports_root, exist_ok=True)
    render_metadata = input_data.get("render_metadata") or {}
    render = db.get(Render, render_metadata.get("render_id")) if render_metadata.get("render_id") else None
    renders = [render] if render is not None else []
    qc_reports = {}
    if render is not None:
        qc_reports[render.id] = {
            "qc_report": input_data.get("qc_report") or [],
            "qc_status": input_data.get("qc_status") or "—",
            "delivery_readiness": "READY",
            "render_metadata": render_metadata,
        }
    approvals = (
        db.query(Approval)
        .filter(Approval.project_id == project.id)
        .order_by(Approval.decided_at.asc(), Approval.id.asc())
        .all()
    )
    from app.render.delivery_report import generate_delivery_report

    report_path = os.path.join(reports_root, f"delivery_{project.slug}.pdf")
    generate_delivery_report(
        project=project,
        renders=renders,
        qc_reports=qc_reports,
        rights_report=input_data.get("rights_report") or [],
        approvals=approvals,
        editing_plan=input_data.get("editing_plan"),
        output_path=report_path,
    )
    manual_path = input_data.get("manual_delivery_path")
    zip_path = os.path.join(reports_root, f"{project.slug}_final_delivery.zip")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.write(report_path, arcname=os.path.basename(report_path))
        if manual_path and os.path.isfile(manual_path):
            archive.write(manual_path, arcname=os.path.basename(manual_path))
        archive.writestr(
            "delivery_manifest.json",
            json.dumps(
                {
                    "project_id": project.id,
                    "slug": project.slug,
                    "render": render_metadata,
                    "qc_status": input_data.get("qc_status"),
                    "platform_packages": input_data.get("platform_packages") or [],
                    "manual_delivery_path": manual_path,
                },
                indent=2,
                default=str,
            ),
        )
    if not os.path.isfile(report_path) or os.path.getsize(report_path) <= 0:
        return ExecutionResult(
            ok=False,
            error="delivery PDF was not produced",
            error_type="delivery_error",
            retryable=False,
        )
    if not os.path.isfile(zip_path) or os.path.getsize(zip_path) <= 0:
        return ExecutionResult(
            ok=False,
            error="final delivery ZIP was not produced",
            error_type="delivery_error",
            retryable=False,
        )
    output = {
        "agent_id": "A01",
        "schema_version": "0.1.0",
        "summary": f"Final delivery package produced for {project.name}.",
        "warnings": [],
        "project_brief": input_data.get("brief"),
        "status_summary": "Final delivery report and ZIP are ready.",
        "approval_request": None,
        "final_report": {
            "delivery_report_path": report_path,
            "delivery_zip_path": zip_path,
            "manual_delivery_path": manual_path,
            "render": render_metadata,
            "qc_status": input_data.get("qc_status"),
        },
    }
    return _validate_service_output("A01", output)


def execute_task(
    db: Session,
    task: Task,
    *,
    session_factory: Optional[Callable[[], Session]] = None,
    controller_client: Any = None,
) -> ExecutionResult:
    """Execute one claimed task using shared inputs and stage dispatch."""
    factory = session_factory or _session_factory_for(db)
    try:
        stage = WorkflowStage(task.stage)
        component = permissions.check_before(db, task)
        originals = permissions.originals_fingerprint(db, task.project_id)
        input_data = build_agent_input(db, task)
        result = _run_stage(db, task, stage, input_data, factory, controller_client)
        # Checked even when the task failed: a failure must not hide a damaged original.
        permissions.check_originals_unchanged(
            component, originals, permissions.originals_fingerprint(db, task.project_id)
        )
        if result.ok:
            permissions.check_created_files(component, result.output_json, input_data.get("project_root"))
        return result
    except permissions.PermissionDenied as exc:
        db.rollback()
        return ExecutionResult(
            ok=False,
            error=str(exc),
            error_type="permission_denied",
            retryable=False,
        )
    except AgentInputValidationError as exc:
        db.rollback()
        no_media = stage in {WorkflowStage.MEDIA_SCAN, WorkflowStage.RIGHTS_INTAKE} and not machine.has_media(db, task.project_id)
        return ExecutionResult(
            ok=False,
            error=machine.HOLD_NO_MEDIA if no_media else str(exc),
            error_type="waiting_for_media" if no_media else "input_validation",
            retryable=False,
            validation_status="INVALID",
        )
    except RenderDispatchError as exc:
        db.rollback()
        return ExecutionResult(
            ok=False,
            error=str(exc),
            error_type="render_dispatch_error",
            retryable=False,
        )
    except RenderLifecycleError as exc:
        db.rollback()
        return ExecutionResult(
            ok=False,
            error=str(exc),
            error_type="render_error",
            retryable=False,
        )
    except TimeoutError as exc:
        db.rollback()
        return ExecutionResult(
            ok=False,
            error=str(exc),
            error_type="resolve_timeout",
            retryable=False,
        )
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        return ExecutionResult(
            ok=False,
            error=f"execution_error: {exc!r}",
            error_type="execution_error",
            retryable=True,
        )


def _run_stage(
    db: Session,
    task: Task,
    stage: WorkflowStage,
    input_data: Dict[str, Any],
    factory: Callable[[], Session],
    controller_client: Any,
) -> ExecutionResult:
    """Run the work for one stage."""
    if stage == WorkflowStage.RESOLVE_TIMELINE:
        return _execute_resolve_timeline(
            db,
            task,
            input_data,
            session_factory=factory,
            controller_client=controller_client,
        )
    if stage == WorkflowStage.RENDER:
        return _execute_render(
            db,
            task,
            input_data,
            session_factory=factory,
            controller_client=controller_client,
        )
    if stage == WorkflowStage.POST_RENDER_QC:
        return _agent_result(A07PostRenderReal().run(input_data))
    if stage == WorkflowStage.PUBLISHING_OR_MANUAL:
        return _execute_publishing(db, task, input_data)
    if stage == WorkflowStage.FINAL_DELIVERY:
        return _execute_final_delivery(db, task, input_data)
    if not task.agent_id:
        return ExecutionResult(
            ok=False,
            error=f"stage {stage.name} has no executable agent",
            error_type="input_validation",
            retryable=False,
        )
    return _agent_result(get_agent(task.agent_id).run(input_data))
