"""Running the photo steps that are not plain agents: the engine for every photo step, the export, the delivery.

Which engine is used follows the render setting: in "resolve" mode the Resolve Photo page through the workstation
controller, otherwise the local engine. Delivery packs only files the owner approved at the final photo approval.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import zipfile
from typing import Any, Callable, Dict, Optional

from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import Project, Task
from app.photo import design
from app.photo.choices import ALL
from app.photo.engine import LocalPhotoEngine, PhotoEngineError, ResolvePhotoEngine
from app.render.dispatcher import render_mode

DEFAULT_EXPORT = {"format": "jpeg", "bit_depth": 8, "long_side": None, "quality": 92, "metadata": True}


def photo_engine(task: Task, project: Project, session_factory: Callable[[], Session], controller_client: Any = None):
    """The engine for this task's photo step."""
    if render_mode() != "resolve":
        return LocalPhotoEngine()
    from app.resolve.client import ResolveControllerClient, new_command

    settings = get_settings()
    controller = controller_client or ResolveControllerClient(
        db_session_factory=session_factory, controller_token=settings.CONTROLLER_SERVICE_TOKEN,
    )
    base = {"project_id": project.id, "project_name": project.name, "expected_project_name": project.name}

    def run_command(command: str, *, critical: bool = True, key: str = "", **payload: Any) -> Dict[str, Any]:
        digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16] if key else ""
        cmd = new_command(command, **{**base, **payload})
        command_id = controller.enqueue(cmd, project_id=project.id, critical=critical, task_id=task.id,
                                        idempotency_key=f"photo:{task.id}:{command}{':' + digest if digest else ''}")
        result = controller.wait_result(command_id, timeout_seconds=settings.RENDER_COMMAND_ACK_TIMEOUT_SECONDS,
                                        poll_interval_seconds=min(1.0, settings.RENDER_STATUS_POLL_INTERVAL_SECONDS),
                                        description=f"{command} acknowledgement")
        if not result.ok:
            raise PhotoEngineError(result.error or f"Resolve {command} failed")
        return result.value or {}

    return ResolvePhotoEngine(run_command)


def _version(input_data: Dict[str, Any]) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", input_data.get("input_version") or "initial")


def _fresh_folder(base: str) -> str:
    """`base`, or when an earlier attempt left files there, the first free `base_try2`, `base_try3`, ...

    Resolve never exports into a folder that has files (nothing is overwritten), so a new attempt after Resolve closed
    in the middle of an export goes next to the old one. The old files are left as they are.
    """
    candidate, attempt = base, 1
    while os.path.isdir(candidate) and os.listdir(candidate):
        attempt += 1
        candidate = f"{base}_try{attempt}"
    return candidate


def export(input_data: Dict[str, Any], engine) -> Dict[str, Any]:
    """Export the approved recipes (and, with the local engine, their designs) to 09_Exports/photos/<version>."""
    choices = input_data.get("photo_choices") or {}
    settings = {**DEFAULT_EXPORT, **((choices.get(ALL) or {}).get("export") or {})}
    recipes = [r for r in (input_data.get("photo_design") or {}).get("recipes", []) if r.get("kept", True)]
    if not recipes:
        raise ValueError("no approved photos to export")
    exports = (input_data.get("folder_paths") or {}).get("09_Exports")
    if not exports:
        raise ValueError("the project has no 09_Exports folder")
    out_dir = os.path.join(exports, "photos", _version(input_data))
    if engine.is_resolve:  # the local engine writes whole files over a cut-off attempt's; Resolve never overwrites
        out_dir = _fresh_folder(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    notes = []
    if engine.is_resolve:
        album = recipes[0].get("album") or "photos"
        engine.apply(recipes, album, f"{_version(input_data)}-export")
        if any((r.get("design") or {}).get("outputs") for r in recipes):
            notes.append("Designs: each is a Fusion composition on the photo in Resolve; export them from Resolve "
                         "(one version per design) — a manual step for now.")
        result = engine.export(recipes, settings, out_dir)
    else:
        result = engine.export(recipes, settings, out_dir, designs=design.render_outputs)
    files = result["files"]
    if not files:
        raise PhotoEngineError("the export produced no files")
    missing = [f["path"] for f in files if not os.path.isfile(f["path"])]
    if missing:
        raise PhotoEngineError(f"the engine reported files that are not there: {', '.join(missing[:3])}")
    photos = sum(1 for f in files if f.get("kind") == "photo")
    designs = len(files) - photos
    summary = f"Exported {photos} photo(s)" + (f" and {designs} design(s)" if designs else "") + \
        f" as {settings['format'].upper()} {settings['bit_depth']}-bit to 09_Exports/photos/{os.path.basename(out_dir)}."
    if not engine.is_resolve:
        notes.append(f"Made by the {engine.note}.")
    warnings = [f"{s['file']}: not exported ({s['why']})" for s in result.get("skipped", [])]
    return {"agent_id": "A18", "summary": summary, "engine": engine.name, "photos": [], "notes": notes,
            "manual_steps": [], "warnings": warnings, "version": input_data.get("input_version") or "initial",
            "settings": settings, "export_dir": out_dir, "files": files, "skipped": result.get("skipped", [])}


def deliver(db: Session, task: Task, input_data: Dict[str, Any]) -> Dict[str, Any]:
    """After the final photo approval: one ZIP of the approved exports with the QC report, in 14_Archive."""
    project = db.get(Project, task.project_id)
    export_out = input_data.get("photo_export") or {}
    qc_out = input_data.get("photo_qc") or {}
    files = [f for f in export_out.get("files", []) if os.path.isfile(f.get("path") or "")]
    if not files:
        raise ValueError("there are no exported files to deliver")
    archive_dir = (input_data.get("folder_paths") or {}).get("14_Archive")
    if not archive_dir:
        raise ValueError("the project has no 14_Archive folder")
    os.makedirs(archive_dir, exist_ok=True)
    slug = project.slug if project else "photos"
    zip_path = os.path.join(archive_dir, f"{slug}_photos_{_version(input_data)}.zip")
    manifest = []
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for f in files:
            name = ("designs/" if f.get("kind") == "design" else "") + os.path.basename(f["path"])
            archive.write(f["path"], arcname=name)
            with open(f["path"], "rb") as fh:
                manifest.append({"file": name, "sha256": hashlib.sha256(fh.read()).hexdigest()})
        report = qc_out.get("report")
        if report and os.path.isfile(report):
            archive.write(report, arcname=os.path.basename(report))
        archive.writestr("delivery_manifest.json", json.dumps(
            {"project_id": task.project_id, "files": manifest, "qc_status": qc_out.get("qc_status"),
             "originals": qc_out.get("originals"), "engine": export_out.get("engine")}, indent=2, default=str))
    return {"agent_id": "A13", "summary": f"{len(files)} approved file(s) packed for delivery.",
            "engine": export_out.get("engine") or "local", "photos": [], "notes": [], "manual_steps": [],
            "warnings": [], "version": input_data.get("input_version") or "initial",
            "delivery_zip_path": zip_path, "files": manifest}


def run(db: Session, task: Task, stage, input_data: Dict[str, Any], session_factory, controller_client,
        agent_runner: Callable[[Dict[str, Any]], Any], validate: Callable[[str, Dict[str, Any]], Any],
        fail: Callable[[str, str], Any]) -> Optional[Any]:
    """Run one photo step; returns the execution result."""
    from app.workflow.stages import WorkflowStage

    project = db.get(Project, task.project_id)
    try:
        engine = photo_engine(task, project, session_factory, controller_client)
        if stage == WorkflowStage.PHOTO_EXPORT:
            return validate("A18", export(input_data, engine))
        if stage == WorkflowStage.PHOTO_DELIVERY:
            return validate("A13", deliver(db, task, input_data))
    except (PhotoEngineError, ValueError) as exc:
        return fail(str(exc), "photo_error")
    input_data["_photo_engine"] = engine
    return agent_runner(input_data)
