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
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy.orm import Session, sessionmaker

from app.agents import permissions
from app.ops.disk import MACHINE_PROBLEMS, OUT_OF_MEMORY, machine_problem, memory_problem_text
from app.agents.a07_post_render import A07PostRenderReal
from app.agents.base import AgentRunResult
from app.agents.input_builder import AgentInputValidationError, build_agent_input
from app.agents.schemas import AGENT_OUTPUT_MODELS
from app.agents.synthetic import get_agent
from app.agents.validator import validate_output
from app.config import get_settings
from app.db.base import SessionLocal
from app.db.models import Approval, Project, Publication, PublishStatus, QCStatus, Render, Task
from app.render.dispatcher import (
    RenderDispatchError,
    RenderLifecycleError,
    dispatch_render,
    render_mode,
)
from app.workflow import machine
from app.workflow.stages import PHOTO_STAGES, WorkflowStage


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
    machine = next((kind for kind in MACHINE_PROBLEMS if error.startswith(f"{kind}: ")), None)
    if machine:  # the worker puts the kind of error in front itself
        error = error[len(machine) + 2:]
    non_retryable = misconfigured or bool(machine) or error.startswith(("schema_error", "source_of_truth"))
    return ExecutionResult(
        ok=False,
        output_json=result.output_json,
        validation_status=result.validation_status,
        error=error,
        error_type=("ai_configuration" if misconfigured else machine if machine
                    else "schema_error" if non_retryable else "agent_error"),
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
    # Every run makes new timelines, named with its version: a timeline already in Resolve (perhaps changed by
    # hand) is never replaced. A retry of the same task keeps its version.
    version = 1 + (
        db.query(Task.id)
        .filter(Task.project_id == project.id, Task.stage == task.stage, Task.created_at < task.created_at,
                Task.output_id.isnot(None))
        .count()
    )
    resolve_root = input_data.get("resolve_project_root")
    if not resolve_root:
        if render_mode() == "resolve":
            raise AgentInputValidationError(task, ["resolve_project_root"])
        resolve_root = os.path.join("/tmp/davance_resolve_projects", project.slug)
    os.makedirs(resolve_root, exist_ok=True)
    fps = float(input_data.get("brief", {}).get("frame_rate") or 30.0)
    from app.media.otio_export import export_blueprint_to_otio, export_edit_to_otio

    edit = (editing_plan.get("editing_blueprint") or {}).get("edit")
    timelines: List[Dict[str, Any]] = []
    if isinstance(edit, dict):
        for kind in ("main", "highlight", "short"):
            part = edit.get(kind) or {}
            if not (part.get("tracks") or {}).get("V1"):
                continue
            name = f"{project.slug}_{kind}_v{version}"
            written = export_edit_to_otio(part, os.path.join(resolve_root, f"{name}.otio"), name, fps=fps)
            written.update(kind=kind, aspect=part.get("aspect"), seconds=part.get("seconds"))
            timelines.append(written)
    else:  # an editing plan from before Phase 7: one track, as before
        name = f"{project.slug}_timeline_v{version}"
        path = os.path.join(resolve_root, f"{name}.otio")
        export_blueprint_to_otio(editing_plan.get("editing_blueprint") or {}, shots, path, project_name=name, fps=fps)
        timelines.append({"kind": "main", "name": name, "otio_path": path, "aspect": "16:9"})
    if not timelines or any(not os.path.isfile(t["otio_path"]) or os.path.getsize(t["otio_path"]) <= 0 for t in timelines):
        return ExecutionResult(
            ok=False,
            error="OTIO timeline export did not produce a file",
            error_type="resolve_timeline_error",
            retryable=False,
        )
    timeline_name = timelines[0]["name"]
    otio_path = timelines[0]["otio_path"]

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

        def run_command(command: str, *, critical: bool = True, key: str = "", **payload: Any):
            cmd = new_command(command, **{**base, **payload})
            command_id = controller.enqueue(
                cmd,
                project_id=project.id,
                critical=critical,
                task_id=task.id,
                idempotency_key=f"timeline:{task.id}:{command}{':' + key if key else ''}",
            )
            result = controller.wait_result(
                command_id,
                timeout_seconds=settings.RENDER_COMMAND_ACK_TIMEOUT_SECONDS,
                poll_interval_seconds=min(1.0, settings.RENDER_STATUS_POLL_INTERVAL_SECONDS),
                description=f"{command} acknowledgement",
            )
            command_results[command + (f":{key}" if key else "")] = {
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
        for timeline in timelines:
            vertical = timeline.get("aspect") == "9:16"
            imported_otio = run_command(
                "import_otio", key=timeline["kind"], otio_path=timeline["otio_path"], timeline_name=timeline["name"],
                expected_timeline_name=timeline["name"],
                timeline_settings={"useCustomSettings": "1", "timelineResolutionWidth": "1080",
                                   "timelineResolutionHeight": "1920"} if vertical else None,
            )
            if not imported_otio.ok:
                return ExecutionResult(
                    ok=False,
                    error=imported_otio.error or f"Resolve OTIO import of {timeline['name']} failed",
                    error_type="resolve_timeline_error",
                    retryable=False,
                )
            timeline["resolve"] = imported_otio.value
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
        "summary": f"Resolve timelines v{version} prepared for {project.name}: " + ", ".join(t["name"] for t in timelines) + ".",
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
            "version": version,
            "timelines": timelines,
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
        memory = memory_problem_text(render.error)
        return ExecutionResult(
            ok=False,
            error=memory or render.error or f"render ended with status {render.status.value}",
            error_type=OUT_OF_MEMORY if memory else "render_error",
            retryable=False,
        )
    conform = (render.command_ids or {}).get("conform") or {}
    manual_steps = list(conform.get("manual_steps") or [])
    extras, extra_warnings = _render_cuts(db, task, project, input_data, session_factory, controller_client)
    output = {
        "agent_id": "A01",
        "schema_version": "0.1.0",
        "summary": f"Verified render {render.filename} completed."
        + "".join(f" {e['kind'].capitalize()}: {e['filename']} (QC {e['qc_status']})." for e in extras if e.get("filename")),
        "warnings": [f"done by hand in Resolve: {step}" for step in manual_steps] + extra_warnings,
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
            "cuts": extras,  # Agent 4's highlight and short, each rendered and checked; approved with the main edit
        },
    }
    return _validate_service_output("A01", output)


CUT_PRESETS = {"highlight": "highlight_16x9", "short": "shorts_9x16"}


def _render_cuts(db: Session, task: Task, project: Project, input_data: Dict[str, Any],
                 session_factory: Callable[[], Session], controller_client: Any) -> tuple[List[Dict[str, Any]], List[str]]:
    """Render the highlight and the short when the edit has them, and run post-render QC on each.

    They wait at the same final render approval as the main edit; nothing is exported or published here.
    """
    from app.render.dispatcher import _kind_shots, _plan_seconds
    from app.render.post_render_qc import post_render_qc
    from app.agents.a07_post_render import is_silent_plan

    cuts: List[Dict[str, Any]] = []
    warnings: List[str] = []
    for kind, preset in CUT_PRESETS.items():
        if not _kind_shots(input_data, kind):
            continue
        try:
            render = dispatch_render(db, task, project, preset_name=preset, exports_root=input_data.get("exports_root"),
                                     client=controller_client, session_factory=session_factory, kind=kind)
        except (RenderLifecycleError, RenderDispatchError) as exc:
            cuts.append({"kind": kind, "preset": preset, "status": "FAILED", "qc_status": "NOT RUN", "error": str(exc)})
            warnings.append(f"the {kind} did not render: {exc}")
            continue
        if render.status.value != "COMPLETED":
            cuts.append({"kind": kind, "preset": preset, "status": render.status.value, "qc_status": "NOT RUN",
                         "error": render.error})
            warnings.append(f"the {kind} render ended {render.status.value}: {render.error}")
            continue
        qc = post_render_qc(render.file_path, preset, expected_duration=_plan_seconds(input_data, kind),
                            loudness_target_preset=preset, expect_silent=is_silent_plan(input_data.get("audio_plan")))
        try:
            render.qc_status = QCStatus(str(qc.get("qc_status", "")).upper())
            db.commit()
        except ValueError:
            pass
        cuts.append({"kind": kind, "preset": preset, "status": "COMPLETED", "render_id": render.id,
                     "filename": render.filename, "file_path": render.file_path, "version": render.version,
                     "duration_seconds": render.duration_seconds, "width": render.width, "height": render.height,
                     "qc_status": qc.get("qc_status"), "qc_report": qc.get("qc_report"),
                     "technical_errors": qc.get("technical_errors") or []})
        if qc.get("technical_errors"):
            warnings.append(f"the {kind} QC found: {'; '.join(map(str, qc['technical_errors']))}")
    return cuts, warnings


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
        no_media = stage in {
            WorkflowStage.MEDIA_SCAN, WorkflowStage.RIGHTS_INTAKE, WorkflowStage.PHOTO_INTAKE, WorkflowStage.PHOTO_RIGHTS,
        } and not machine.has_media(db, task.project_id)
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
        problem = machine_problem(exc)
        if problem:  # a full disk or no memory: trying again in a few seconds cannot help, wait for the owner
            return ExecutionResult(ok=False, error=problem[1], error_type=problem[0], retryable=False)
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
    if stage in PHOTO_STAGES and stage != WorkflowStage.PHOTO_RIGHTS:
        from app.photo import runner

        return runner.run(
            db, task, stage, input_data, factory, controller_client,
            agent_runner=lambda data: _agent_result(get_agent(task.agent_id).run(data)),
            validate=_validate_service_output,
            fail=lambda error, kind: ExecutionResult(ok=False, error=error, error_type=kind, retryable=False),
        )
    if not task.agent_id:
        return ExecutionResult(
            ok=False,
            error=f"stage {stage.name} has no executable agent",
            error_type="input_validation",
            retryable=False,
        )
    return _agent_result(get_agent(task.agent_id).run(input_data))
