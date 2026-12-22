"""Shared agent input construction for HTTP and in-process workers.

This is the single implementation used by both worker paths. It reads the
project, authoritative asset inventory, latest valid upstream artifact for
each stage, approvals, project paths, and verified render metadata.

Stale artifacts are never passed as valid inputs. An upstream output is
eligible only when it is the current output of the latest task for its
stage, that task succeeded/was approved, validation passed, the producing
agent matches the stage, and any required owner approval matches the exact
artifact reference and version.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import AgentOutput, Approval, ApprovalDecision, Project, ProjectAsset, Render, RenderStatus, Task, ValidationStatus
from app.workflow.stages import STAGE_AGENTS, WorkflowStage
from app.workflow.states import TaskStatus


class AgentInputValidationError(ValueError):
    """Required production inputs are missing, stale, or invalid."""

    def __init__(self, task: Task, missing: Iterable[str]):
        self.task_id = task.id
        self.stage = task.stage
        self.agent_id = task.agent_id
        self.missing = sorted(set(missing))
        super().__init__(
            f"invalid inputs for stage {task.stage} agent {task.agent_id}: "
            + ", ".join(self.missing)
        )


_ORIGINAL_FOLDERS = {"02_Raw_Footage", "03_Audio", "04_Images", "05_Stock_Media"}
_PROJECT_FOLDERS = [
    "00_Project_Manifest",
    "01_Project_Brief",
    "02_Raw_Footage",
    "03_Audio",
    "04_Images",
    "05_Stock_Media",
    "06_AI_Assets",
    "07_Resolve_Project",
    "08_Proxy_Media",
    "09_Exports",
    "10_Thumbnails",
    "11_SEO_Package",
    "12_License_Evidence",
    "13_Reports",
    "14_Archive",
]

# Approval required before an artifact may be consumed downstream.
_GATED_ARTIFACTS: Dict[WorkflowStage, tuple[str, WorkflowStage]] = {
    WorkflowStage.EDITING_PLAN: ("editing_plan", WorkflowStage.EDITING_PLAN_APPROVAL),
    WorkflowStage.COLOR: ("color_grade", WorkflowStage.COLOR_APPROVAL),
    WorkflowStage.AUDIO: ("audio_mix", WorkflowStage.AUDIO_APPROVAL),
    WorkflowStage.FINAL_RIGHTS_REVIEW: ("final_rights_review", WorkflowStage.FINAL_RIGHTS_REVIEW),
    WorkflowStage.POST_RENDER_QC: ("final_render", WorkflowStage.FINAL_RENDER_APPROVAL),
    WorkflowStage.SOCIAL_PUBLISHING_PACKAGE: ("package", WorkflowStage.PACKAGE_APPROVAL),
    # Photo projects: the plan, the finished edit and the checked exports each wait for your approval.
    WorkflowStage.PHOTO_INTAKE: ("photo_plan", WorkflowStage.PHOTO_PLAN_APPROVAL),
    WorkflowStage.PHOTO_DESIGN: ("photo_edit", WorkflowStage.PHOTO_EDIT_APPROVAL),
    WorkflowStage.PHOTO_QC: ("photo_final", WorkflowStage.PHOTO_FINAL_APPROVAL),
}


_PHOTO_OUTPUT_KEYS: Dict[WorkflowStage, str] = {
    WorkflowStage.PHOTO_INTAKE: "photo_intake",
    WorkflowStage.PHOTO_COLOR: "photo_color",
    WorkflowStage.PHOTO_RETOUCH: "photo_retouch",
    WorkflowStage.PHOTO_COMPOSITE: "photo_composite",
    WorkflowStage.PHOTO_DESIGN: "photo_design",
    WorkflowStage.PHOTO_EXPORT: "photo_export",
    WorkflowStage.PHOTO_QC: "photo_qc",
    WorkflowStage.PHOTO_DELIVERY: "photo_delivery",
}


def _is_within(path: str, root: str) -> bool:
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except (OSError, ValueError):
        return False


def _asset_dict(asset: ProjectAsset) -> Dict[str, Any]:
    metadata = asset.metadata_json or {}
    return {
        "id": asset.id,
        "asset_ref": asset.file_path,
        "file_path": asset.file_path,
        "folder": asset.folder,
        "sha256": asset.sha256 or "",
        "size": asset.size,
        "mime": asset.mime,
        "rights_state": asset.rights_state.value if asset.rights_state else None,
        "license_type": metadata.get("license_type"),
        "evidence_pointer": asset.evidence_pointer,
        "attribution": asset.attribution,
        "attribution_required": metadata.get("attribution_required"),
        "commercial_use": metadata.get("commercial_use", True),
        "expires_at": metadata.get("expires_at"),
        "ai_generated": bool(metadata.get("ai_generated") or "06_AI_Assets" in asset.file_path),
        "is_proxy": asset.is_proxy,
        "is_processed": asset.is_processed,
        "source_asset_id": asset.source_asset_id,
        "replaces_asset_id": asset.replaces_asset_id,
        "metadata": metadata,
    }


def _approval_exists(
    db: Session,
    *,
    project_id: str,
    approval_type: str,
    output: AgentOutput,
) -> bool:
    version = output.artifact_version or output.input_version or "default"
    return (
        db.query(Approval.id)
        .filter(
            Approval.project_id == project_id,
            Approval.approval_type == approval_type,
            Approval.artifact_ref == f"agent_outputs:{output.id}",
            Approval.artifact_version == version,
            Approval.decision == ApprovalDecision.APPROVE,
        )
        .first()
        is not None
    )


def _latest_valid_outputs(
    db: Session, task: Task
) -> Dict[WorkflowStage, tuple[Task, AgentOutput]]:
    """Return latest valid artifact per upstream stage.

    If the newest task for a stage is a correction, failure, superseded
    task, or otherwise not succeeded/approved, the older artifact is stale
    for production purposes and is omitted.
    """
    tasks = (
        db.query(Task)
        .filter(Task.project_id == task.project_id, Task.stage < task.stage)
        .order_by(Task.stage.asc(), Task.created_at.asc(), Task.id.asc())
        .all()
    )
    latest_by_stage: Dict[WorkflowStage, Task] = {}
    for candidate in tasks:
        try:
            stage = WorkflowStage(candidate.stage)
        except ValueError:
            continue
        latest_by_stage[stage] = candidate

    selected: Dict[WorkflowStage, tuple[Task, AgentOutput]] = {}
    for stage, upstream_task in latest_by_stage.items():
        if upstream_task.status not in {TaskStatus.SUCCEEDED, TaskStatus.APPROVED}:
            continue
        if upstream_task.output_id is None:
            continue
        expected_agents = STAGE_AGENTS.get(stage, [])
        if expected_agents and upstream_task.agent_id not in expected_agents:
            continue
        output = db.get(AgentOutput, upstream_task.output_id)
        if output is None:
            continue
        if output.project_id != task.project_id or output.task_id != upstream_task.id:
            continue
        if output.validation_status != ValidationStatus.VALID:
            continue
        if expected_agents and output.agent_id not in expected_agents:
            continue

        gated = _GATED_ARTIFACTS.get(stage)
        if gated is not None:
            approval_type, gate_stage = gated
            # The artifact may be consumed by its gate itself, but not by
            # stages after the gate until exact approval exists. Final
            # rights is a self-gate and must itself be APPROVED downstream.
            if task.stage > int(gate_stage):
                if stage == WorkflowStage.FINAL_RIGHTS_REVIEW and upstream_task.status != TaskStatus.APPROVED:
                    continue
                if not _approval_exists(
                    db,
                    project_id=task.project_id,
                    approval_type=approval_type,
                    output=output,
                ):
                    continue
                # Publishing/manual delivery additionally requires the
                # separate publish approval on the exact package artifact.
                if (
                    stage == WorkflowStage.SOCIAL_PUBLISHING_PACKAGE
                    and task.stage >= int(WorkflowStage.PUBLISHING_OR_MANUAL)
                    and not _approval_exists(
                        db,
                        project_id=task.project_id,
                        approval_type="publish",
                        output=output,
                    )
                ):
                    continue
        selected[stage] = (upstream_task, output)
    return selected


def _render_is_verified(render: Render) -> bool:
    return bool(
        render.status == RenderStatus.COMPLETED
        and render.sha256
        and len(render.sha256) == 64
        and render.size
        and render.size > 0
        and render.duration_seconds
        and render.duration_seconds > 0
        and render.width
        and render.width > 0
        and render.height
        and render.height > 0
        and render.fps
        and render.fps > 0
        and render.codec
    )


def _latest_verified_render(db: Session, project_id: str) -> Optional[Render]:
    from app.render.dispatcher import main_renders

    renders = (
        main_renders(db.query(Render).filter(Render.project_id == project_id, Render.status == RenderStatus.COMPLETED))
        .order_by(Render.version.desc(), Render.completed_at.desc(), Render.created_at.desc(), Render.id.desc())
        .all()
    )
    return next((render for render in renders if _render_is_verified(render)), None)


def _required_inputs(task: Task) -> list[str]:
    stage = WorkflowStage(task.stage)
    settings = get_settings()
    resolve_mode = settings.RENDER_MODE == "resolve" or (
        settings.RENDER_MODE == "auto" and settings.APP_ENV == "production"
    )
    required: Dict[WorkflowStage, list[str]] = {
        WorkflowStage.PROJECT_INTAKE: ["brief"],
        WorkflowStage.MEDIA_SCAN: ["brief", "files"],
        WorkflowStage.RIGHTS_INTAKE: ["brief", "assets", "project_root"],
        WorkflowStage.FOOTAGE_ANALYSIS: ["brief", "files", "media_scan"],
        WorkflowStage.EDITING_PLAN: ["brief", "media_inventory", "rights_report"],
        WorkflowStage.RESOLVE_TIMELINE: ["brief", "media_inventory", "editing_plan"],
        WorkflowStage.COLOR: ["brief", "media_inventory", "editing_plan"],
        WorkflowStage.FUSION: ["brief", "editing_plan", "color_plan"],
        WorkflowStage.AUDIO: ["brief", "media_inventory", "rights_report", "project_root"],
        WorkflowStage.FINAL_RIGHTS_REVIEW: ["brief", "assets", "fusion_plan", "audio_plan", "project_root"],
        WorkflowStage.PRE_RENDER_QC: [
            "brief",
            "media_inventory",
            "editing_plan",
            "color_plan",
            "fusion_plan",
            "audio_plan",
            "rights_report",
        ],
        WorkflowStage.RENDER: [
            "brief",
            "editing_plan",
            "color_plan",
            "fusion_plan",
            "audio_plan",
            "rights_report",
            "pre_render_qc",
            "project_root",
        ],
        WorkflowStage.POST_RENDER_QC: [
            "brief",
            "render_file_path",
            "render_metadata",
            "preset_name",
        ],
        WorkflowStage.THUMBNAIL: ["brief", "editing_plan", "qc_report", "render_metadata", "thumbnails_root"],
        WorkflowStage.SEO: ["brief", "editing_plan", "qc_report", "render_metadata"],
        WorkflowStage.SOCIAL_PUBLISHING_PACKAGE: [
            "brief",
            "seo_package",
            "thumbnails",
            "rights_report",
            "render_file_path",
            "render_metadata",
            "seo_package_root",
        ],
        WorkflowStage.PUBLISHING_OR_MANUAL: [
            "brief",
            "platform_packages",
            "seo_package",
            "thumbnails",
            "rights_report",
            "render_file_path",
            "render_metadata",
            "seo_package_root",
        ],
        WorkflowStage.FINAL_DELIVERY: [
            "brief",
            "platform_packages",
            "rights_report",
            "qc_report",
            "render_metadata",
            "project_root",
        ],
        WorkflowStage.PHOTO_INTAKE: ["brief", "files"],
        WorkflowStage.PHOTO_RIGHTS: ["brief", "assets"],
        WorkflowStage.PHOTO_COLOR: ["brief", "photo_intake"],
        WorkflowStage.PHOTO_RETOUCH: ["brief", "photo_intake", "photo_color"],
        WorkflowStage.PHOTO_COMPOSITE: ["brief", "photo_intake", "photo_retouch"],
        WorkflowStage.PHOTO_DESIGN: ["brief", "photo_intake", "photo_composite"],
        WorkflowStage.PHOTO_EXPORT: ["brief", "photo_design"],
        WorkflowStage.PHOTO_QC: ["brief", "photo_intake", "photo_design", "photo_export"],
        WorkflowStage.PHOTO_DELIVERY: ["brief", "photo_export", "photo_qc"],
    }
    result = list(required.get(stage, ["brief"]))
    if stage == WorkflowStage.RESOLVE_TIMELINE and resolve_mode:
        result.append("project_root")
    return result


def _validate_required(task: Task, input_data: Dict[str, Any]) -> None:
    missing: list[str] = []
    for key in _required_inputs(task):
        value = input_data.get(key)
        if value is None or value == "" or value == [] or value == {}:
            # rights_report may legitimately be an empty list only when the
            # authoritative asset inventory is also empty; required asset
            # stages prevent that in the normal workflow. Keep the key's
            # presence meaningful rather than treating [] as missing here.
            if key == "rights_report" and key in input_data:
                continue
            missing.append(key)
    brief = input_data.get("brief") or {}
    if not brief.get("name") or not brief.get("type"):
        missing.append("brief.name/type")
    if missing:
        raise AgentInputValidationError(task, missing)


def project_brief(project: Project) -> Dict[str, Any]:
    """The brief every agent gets: the brief JSON, with the project's own identity fields on top.

    Brief JSON may add creative context, but canonical project identity fields
    always win so stale JSON cannot overwrite slug/paths/spec.
    """
    brief: Dict[str, Any] = dict(project.brief or {})
    brief.update(
        {
            "project_id": project.id,
            "name": project.name,
            "slug": project.slug,
            "type": project.type,
            "target_platforms": project.target_platforms,
            "target_duration": project.target_duration,
            "aspect_ratio": project.aspect_ratio,
            "frame_rate": project.frame_rate,
            "resolution": project.resolution,
            "root_path": project.root_path,
        }
    )
    return brief


def build_agent_input(db: Session, task: Task) -> Dict[str, Any]:
    """Build and validate the complete input for one workflow task."""
    project = db.get(Project, task.project_id)
    if project is None:
        raise AgentInputValidationError(task, ["project"])

    brief = project_brief(project)

    assets = (
        db.query(ProjectAsset)
        .filter(ProjectAsset.project_id == task.project_id)
        .order_by(ProjectAsset.folder.asc(), ProjectAsset.file_path.asc(), ProjectAsset.id.asc())
        .all()
    )
    asset_inventory = [_asset_dict(asset) for asset in assets]
    files = [item for item in asset_inventory if item["folder"] in _ORIGINAL_FOLDERS]

    input_data: Dict[str, Any] = {
        "project_id": task.project_id,
        "task_id": task.id,
        "stage": task.stage,
        "stage_name": WorkflowStage(task.stage).name,
        "agent_id": task.agent_id,
        "input_version": task.input_version,
        "brief": brief,
        "asset_inventory": asset_inventory,
        "assets": asset_inventory,
        "files": files,
    }

    if ".rev" in (task.input_version or ""):
        change = (
            db.query(Approval)
            .filter(Approval.project_id == task.project_id, Approval.decision == ApprovalDecision.REQUEST_CHANGES)
            .order_by(Approval.decided_at.desc(), Approval.id.desc())
            .first()
        )
        if change is not None and change.comments:
            input_data["owner_change_request"] = {"approval_type": change.approval_type.value, "comments": change.comments}

    if project.root_path:
        root = str(Path(project.root_path))
        folder_paths: Dict[str, str] = {}
        supplied = project.folder_paths or {}
        for folder in _PROJECT_FOLDERS:
            candidate = supplied.get(folder) or os.path.join(root, folder)
            if not _is_within(str(candidate), root):
                raise AgentInputValidationError(task, [f"folder_paths.{folder} outside project_root"])
            folder_paths[folder] = str(candidate)
        input_data.update(
            {
                "project_root": root,
                "folder_paths": folder_paths,
                "thumbnails_root": folder_paths["10_Thumbnails"],
                "seo_package_root": folder_paths["11_SEO_Package"],
                "exports_root": folder_paths["09_Exports"],
                "reports_root": folder_paths["13_Reports"],
                "resolve_project_root": folder_paths["07_Resolve_Project"],
            }
        )
        brief["folder_paths"] = folder_paths

    selected = _latest_valid_outputs(db, task)
    provenance: Dict[str, Any] = {}
    for stage, (upstream_task, output) in selected.items():
        provenance[stage.name] = {
            "task_id": upstream_task.id,
            "output_id": output.id,
            "agent_id": output.agent_id,
            "artifact_version": output.artifact_version or output.input_version,
            "input_version": output.input_version,
        }
        data = output.output_json or {}
        if stage == WorkflowStage.PROJECT_INTAKE:
            input_data["project_intake"] = data
        elif stage == WorkflowStage.MEDIA_SCAN:
            input_data["media_scan"] = data
            if data.get("media_inventory"):
                input_data.setdefault("media_inventory", data["media_inventory"])
        elif stage == WorkflowStage.RIGHTS_INTAKE:
            report = data.get("rights_report", [])
            input_data["rights_intake_report"] = report
            input_data.setdefault("rights_report", report)
            input_data["rights_intake"] = data
        elif stage == WorkflowStage.FOOTAGE_ANALYSIS:
            input_data["media_inventory"] = data.get("media_inventory", [])
            input_data["footage_analysis"] = data
        elif stage == WorkflowStage.EDITING_PLAN:
            input_data["editing_plan"] = data
        elif stage == WorkflowStage.RESOLVE_TIMELINE:
            input_data["resolve_timeline"] = data
            input_data["timeline_plan"] = data
        elif stage == WorkflowStage.COLOR:
            input_data["color_plan"] = data
        elif stage == WorkflowStage.FUSION:
            input_data["fusion_plan"] = data
        elif stage == WorkflowStage.AUDIO:
            input_data["audio_plan"] = data
        elif stage == WorkflowStage.FINAL_RIGHTS_REVIEW:
            report = data.get("rights_report", [])
            input_data["final_rights_report"] = report
            input_data["rights_report"] = report
            input_data["final_rights_review"] = data
        elif stage == WorkflowStage.PRE_RENDER_QC:
            input_data["pre_render_qc"] = data
            input_data.setdefault("qc_report", data.get("qc_report", []))
            input_data["pre_render_qc_report"] = data.get("qc_report", [])
        elif stage == WorkflowStage.RENDER:
            input_data["render_output"] = data
        elif stage == WorkflowStage.POST_RENDER_QC:
            input_data["post_render_qc"] = data
            input_data["qc_report"] = data.get("qc_report", [])
            input_data["qc_status"] = data.get("qc_status")
        elif stage == WorkflowStage.THUMBNAIL:
            input_data["thumbnails"] = data.get("thumbnails", [])
            input_data["thumbnail_output"] = data
        elif stage == WorkflowStage.SEO:
            input_data["seo_package"] = data
        elif stage == WorkflowStage.SOCIAL_PUBLISHING_PACKAGE:
            input_data["platform_packages"] = data.get("platform_packages", [])
            input_data["publishing_package"] = data
            if data.get("manual_delivery_path"):
                input_data["manual_delivery_path"] = data["manual_delivery_path"]
        elif stage == WorkflowStage.PUBLISHING_OR_MANUAL:
            input_data["publishing_output"] = data
            if data.get("platform_packages"):
                input_data.setdefault("platform_packages", data["platform_packages"])
            if data.get("manual_delivery_path"):
                input_data["manual_delivery_path"] = data["manual_delivery_path"]
        elif stage == WorkflowStage.FINAL_DELIVERY:
            input_data["final_delivery"] = data
        elif stage == WorkflowStage.PHOTO_RIGHTS:
            report = data.get("rights_report", [])
            input_data["rights_report"] = report
            input_data["rights_intake"] = data
        elif stage in _PHOTO_OUTPUT_KEYS:
            input_data[_PHOTO_OUTPUT_KEYS[stage]] = data
    input_data["artifact_sources"] = provenance

    # Photo projects: the owner's choices on the Photos page; every photo agent applies them.
    if task.stage > 100:
        from app.photo.choices import in_force as photo_choices_in_force

        input_data["photo_choices"] = photo_choices_in_force(db, task.project_id)

    # The owner's and editors' changes on the Edit page; Agent 4 applies them on every run.
    if task.stage == int(WorkflowStage.EDITING_PLAN):
        from app.editing.changes import in_force

        input_data["edit_overrides"] = in_force(db, task.project_id)

    # Changes to the publishing package from the Review page; Agent 10 applies them on every run.
    if task.stage == int(WorkflowStage.SEO):
        from app.publishing.changes import in_force as package_changes_in_force

        input_data["package_changes"] = package_changes_in_force(db, task.project_id)

    # Transcripts given on the Finish page; the audio step makes subtitles from them.
    if task.stage == int(WorkflowStage.AUDIO):
        from app.voice.stored import in_force as transcripts_in_force

        input_data["transcripts"] = transcripts_in_force(db, task.project_id)

    # Research the owner approved; nothing from a report that is waiting or rejected.
    from app.research.report import approved_for_agents

    research = approved_for_agents(db, task.project_id)
    if research is not None:
        input_data["research"] = research

    # Verified render metadata is required for post-render QC and every
    # downstream delivery stage. Incomplete/legacy render rows are ignored.
    render = _latest_verified_render(db, task.project_id)
    if render is not None and task.stage >= int(WorkflowStage.POST_RENDER_QC):
        editing_plan = input_data.get("editing_plan") or {}
        blueprint = editing_plan.get("editing_blueprint") if isinstance(editing_plan, dict) else {}
        expected_duration = None
        if isinstance(blueprint, dict):
            expected_duration = blueprint.get("target_duration")
        expected_duration = expected_duration or project.target_duration
        metadata = {
            "render_id": render.id,
            "task_id": render.task_id,
            "preset": render.preset,
            "preset_name": render.preset,
            "version": render.version,
            "filename": render.filename,
            "file_path": render.file_path,
            "sha256": render.sha256,
            "size": render.size,
            "duration_seconds": render.duration_seconds,
            "codec": render.codec,
            "width": render.width,
            "height": render.height,
            "fps": render.fps,
            "qc_status": render.qc_status.value if render.qc_status else None,
            "status": render.status.value,
            "resolve_job_id": render.resolve_job_id,
            "completed_at": render.completed_at.isoformat() if render.completed_at else None,
        }
        input_data.update(
            {
                "render_file_path": render.file_path,
                "render_file_preset": render.preset,
                "preset_name": render.preset,
                "render_metadata": metadata,
                "expected_duration": expected_duration,
                "loudness_target_preset": render.preset,
            }
        )

    _validate_required(task, input_data)
    return input_data
