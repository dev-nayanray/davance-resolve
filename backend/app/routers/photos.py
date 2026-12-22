"""Photos page (Agents 13-18): every photo with its measurements, previews, your choices, the steps and decisions.

- Everyone with access sees the photos, what was measured, the previews of each step and the QC report.
- Editors and the owner make choices: keep or leave out, colour, look, exposure, crop, retouching, background,
  areas to remove, and for the whole project the formats, the text and the export settings.
- Only the owner decides at the plan, the edit and the final approval, asks for a revision, and downloads the
  exported files before the final approval. The delivery ZIP exists, and can be downloaded, only after it.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Literal, Optional
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth.rbac import CurrentUser, require_editor, require_owner, require_viewer
from app.db.base import get_db
from app.db.models import AgentOutput, Approval, ApprovalDecision, Event, Project, Task
from app.media import preview as media_preview
from app.photo import choices as photo_choices
from app.photo.choices import ALL, EXPORT_FORMATS, FIELDS, FORMATS
from app.photo.recipe import LOOKS
from app.workflow import machine
from app.workflow.stages import PHOTO_STAGES, STAGE_AGENTS, WorkflowStage
from app.workflow.states import TaskStatus

router = APIRouter(prefix="/projects/{project_id}/photos", tags=["photos"])

GATES = {"plan": WorkflowStage.PHOTO_PLAN_APPROVAL, "edit": WorkflowStage.PHOTO_EDIT_APPROVAL,
         "final": WorkflowStage.PHOTO_FINAL_APPROVAL}
APPROVAL_TYPES = {"plan": "photo_plan", "edit": "photo_edit", "final": "photo_final"}
STEP_NAMES = {
    WorkflowStage.PHOTO_INTAKE: "Intake and plan", WorkflowStage.PHOTO_RIGHTS: "Rights",
    WorkflowStage.PHOTO_PLAN_APPROVAL: "Your plan approval", WorkflowStage.PHOTO_COLOR: "Colour",
    WorkflowStage.PHOTO_RETOUCH: "Retouching", WorkflowStage.PHOTO_COMPOSITE: "Compositing",
    WorkflowStage.PHOTO_DESIGN: "Design", WorkflowStage.PHOTO_EDIT_APPROVAL: "Your edit approval",
    WorkflowStage.PHOTO_EXPORT: "Export", WorkflowStage.PHOTO_QC: "QC",
    WorkflowStage.PHOTO_FINAL_APPROVAL: "Your final approval", WorkflowStage.PHOTO_DELIVERY: "Delivery",
}
# The steps a revision can go back to, per decision.
REDO = {
    "plan": {"intake": WorkflowStage.PHOTO_INTAKE},
    "edit": {"colour": WorkflowStage.PHOTO_COLOR, "retouching": WorkflowStage.PHOTO_RETOUCH,
             "compositing": WorkflowStage.PHOTO_COMPOSITE, "design": WorkflowStage.PHOTO_DESIGN},
    "final": {"export": WorkflowStage.PHOTO_EXPORT, "colour": WorkflowStage.PHOTO_COLOR,
              "retouching": WorkflowStage.PHOTO_RETOUCH, "compositing": WorkflowStage.PHOTO_COMPOSITE,
              "design": WorkflowStage.PHOTO_DESIGN},
}
PREVIEW_STEPS = ((WorkflowStage.PHOTO_COLOR, "colour"), (WorkflowStage.PHOTO_RETOUCH, "retouching"),
                 (WorkflowStage.PHOTO_COMPOSITE, "compositing"), (WorkflowStage.PHOTO_DESIGN, "final"))


def _project(db: Session, project_id: str) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "project not found")
    if (project.type or "").lower() != "photo":
        raise HTTPException(status.HTTP_409_CONFLICT, "this is not a photo project")
    return project


def _latest(db: Session, project_id: str, stage: WorkflowStage) -> Optional[Task]:
    return (db.query(Task).filter(Task.project_id == project_id, Task.stage == int(stage))
            .order_by(Task.created_at.desc(), Task.id.desc()).first())


def _output(db: Session, project_id: str, stage: WorkflowStage) -> Optional[AgentOutput]:
    """The newest result of a step that finished."""
    task = (db.query(Task).filter(Task.project_id == project_id, Task.stage == int(stage),
                                  Task.status.in_([TaskStatus.SUCCEEDED, TaskStatus.APPROVED]))
            .order_by(Task.created_at.desc(), Task.id.desc()).first())
    return db.get(AgentOutput, task.output_id) if task is not None and task.output_id else None


def _approved(db: Session, project_id: str, gate: str) -> bool:
    """Is the newest result the gate decides on approved, exactly as it is?"""
    stage = machine._artifact_stage(GATES[gate])
    output = _output(db, project_id, stage)
    if output is None:
        return False
    return db.query(Approval.id).filter(
        Approval.project_id == project_id, Approval.approval_type == APPROVAL_TYPES[gate],
        Approval.artifact_ref == f"agent_outputs:{output.id}", Approval.artifact_version == machine.output_version(output),
        Approval.decision == ApprovalDecision.APPROVE).first() is not None


def _gate(db: Session, project_id: str, name: str) -> Dict[str, Any]:
    task = _latest(db, project_id, GATES[name])
    artifact = machine.gate_artifact(db, task) if task is not None else None
    decisions = (db.query(Approval).filter(Approval.project_id == project_id,
                                           Approval.approval_type == APPROVAL_TYPES[name])
                 .order_by(Approval.decided_at.desc(), Approval.id.desc()).limit(10).all())
    return {
        "status": task.status.value if task else None,
        "waiting": bool(task is not None and artifact is not None and machine.is_awaiting_decision(db, task)),
        "approved": _approved(db, project_id, name),
        "artifact_ref": f"agent_outputs:{artifact.id}" if artifact else None,
        "artifact_version": machine.output_version(artifact) if artifact else None,
        "redo_steps": list(REDO[name]),
        "decisions": [{"decision": a.decision.value, "comments": a.comments, "version": a.artifact_version,
                       "decided_at": a.decided_at.isoformat() if a.decided_at else None} for a in decisions],
    }


def _steps(db: Session, project_id: str) -> List[Dict[str, Any]]:
    out = []
    for stage in PHOTO_STAGES:
        task = _latest(db, project_id, stage)
        output = db.get(AgentOutput, task.output_id) if task is not None and task.output_id else None
        out.append({"stage": int(stage), "name": STEP_NAMES[stage], "is_decision": not STAGE_AGENTS[stage],
                    "status": task.status.value if task else "NOT_CREATED", "version": task.input_version if task else None,
                    "summary": (output.output_json or {}).get("summary") if output else None,
                    "error": task.last_error if task is not None and task.status == TaskStatus.FAILED else None,
                    "hold": task.hold_reason if task else None})
    return out


def _file_url(project_id: str, path: Optional[str]) -> Optional[str]:
    """The logged-in link: for downloads, and for checks. It decides access on every request."""
    return f"/projects/{project_id}/photos/file?{urlencode({'path': path})}" if path else None


def _src(project: Project, path: Optional[str]) -> Optional[str]:
    """A short-lived signed link an <img> tag can show without the login token (see app.media.preview).

    Only signed for files this person may see (the caller checks) and that a browser can show."""
    return media_preview.sign(path) if media_preview.allowed(path, project) else None


@router.get("")
def overview(project_id: str, user: CurrentUser = Depends(require_viewer), db: Session = Depends(get_db)) -> Dict[str, Any]:
    project = _project(db, project_id)
    data = {stage: (o.output_json or {}) if (o := _output(db, project_id, stage)) else {} for stage in PHOTO_STAGES}
    choices = photo_choices.in_force(db, project_id)
    manual: Dict[str, List[Dict[str, Any]]] = {}
    for stage in PHOTO_STAGES:
        for step in data[stage].get("manual_steps") or []:
            manual.setdefault(step.get("photo") or ALL, []).append({**step, "from": STEP_NAMES[stage]})
    photos = []
    for row in data[WorkflowStage.PHOTO_INTAKE].get("photos", []):
        sha = row["photo"]
        previews = [{"step": "original", "url": _file_url(project_id, row.get("preview")),
                     "src": _src(project, row.get("preview"))}]
        designs: List[Dict[str, Any]] = []
        for stage, name in PREVIEW_STEPS:
            step_row = next((r for r in data[stage].get("photos", []) if r.get("photo") == sha), None)
            if step_row and step_row.get("preview"):
                previews.append({"step": name, "url": _file_url(project_id, step_row["preview"]),
                                 "src": _src(project, step_row["preview"]), "reasons": step_row.get("reasons") or []})
            if stage == WorkflowStage.PHOTO_DESIGN and step_row:
                paths = step_row.get("design_previews") or []
                designs = [{**d, "url": _file_url(project_id, paths[i]) if i < len(paths) else None,
                            "src": _src(project, paths[i]) if i < len(paths) else None}
                           for i, d in enumerate(step_row.get("designs") or [])]
        qc_rows = [r for r in data[WorkflowStage.PHOTO_QC].get("photos", []) if r.get("photo") == sha]
        m = row.get("measurements") or {}
        photos.append({
            "photo": sha, "file": row["file"], "raw": row.get("raw"), "verdict": row.get("verdict"),
            "kept": row.get("kept"), "problems": row.get("problems") or [], "needs": row.get("needs") or [],
            "duplicate_of": row.get("duplicate_of"), "metadata": row.get("metadata") or {},
            "measured": {"sharpness": (m.get("sharpness") or {}).get("sharpest_part"),
                         "exposure_median": (m.get("exposure") or {}).get("median"),
                         "suggested_stops": (m.get("exposure") or {}).get("suggested_stops"),
                         "cast": (m.get("white_balance") or {}).get("cast"), "noise": m.get("noise_sigma"),
                         "faces": None if m.get("faces") is None else len(m["faces"])} if m else None,
            "previews": previews, "designs": designs,
            "choices": choices.get(sha, {}), "manual_steps": manual.get(sha, []),
            "qc": [{"file": r["file"], "kind": r["kind"], "verdict": r["verdict"]} for r in qc_rows],
        })
    gates = {name: _gate(db, project_id, name) for name in GATES}
    export_out = data[WorkflowStage.PHOTO_EXPORT]
    qc_out = data[WorkflowStage.PHOTO_QC]
    delivered = data[WorkflowStage.PHOTO_DELIVERY]
    final_ok = gates["final"]["approved"]
    unlocked = final_ok or user.is_owner
    return {
        "project_id": project_id, "steps": _steps(db, project_id), "photos": photos,
        "project_choices": choices.get(ALL, {}), "manual_steps": manual.get(ALL, []),
        "engine": export_out.get("engine") or data[WorkflowStage.PHOTO_INTAKE].get("engine"),
        "notes": sorted({n for stage in PHOTO_STAGES for n in data[stage].get("notes") or []}),
        "gates": gates,
        "export": {"files": [{"file": os.path.basename(f["path"]), "kind": f.get("kind"), "format": f.get("format"),
                              "width": f.get("width"), "height": f.get("height"),
                              "url": _file_url(project_id, f["path"]) if unlocked else None,
                              "src": _src(project, f["path"]) if unlocked else None}
                             for f in export_out.get("files", [])],
                   "settings": export_out.get("settings"), "skipped": export_out.get("skipped") or []},
        "qc": {"status": qc_out.get("qc_status"), "counts": qc_out.get("counts"), "originals": qc_out.get("originals"),
               "summary": qc_out.get("summary")},
        "delivery": {"allowed": bool(final_ok and delivered.get("delivery_zip_path")),
                     "why": None if final_ok else "locked until you give the final approval"},
        "history": photo_choices.history(db, project_id)[:50],
        "options": {"fields": FIELDS, "formats": {k: v["label"] for k, v in FORMATS.items()},
                    "looks": {k: k.replace("_", " ") for k in LOOKS}, "export_formats": list(EXPORT_FORMATS)},
        "you": {"role": user.role, "can_change": user.role in ("owner", "editor"), "can_decide": user.is_owner},
    }


def _allowed_file(db: Session, project: Project, path: str, user: CurrentUser) -> str:
    folders = project.folder_paths or {}
    real = os.path.realpath(path)

    def inside(folder: Optional[str]) -> bool:
        if not folder:
            return False
        base = os.path.realpath(folder)
        return os.path.normcase(real).startswith(os.path.normcase(base) + os.sep)

    if inside(os.path.join(folders.get("08_Proxy_Media", ""), "photo")):
        return real
    if inside(os.path.join(folders.get("09_Exports", ""), "photos")):
        if user.is_owner or _approved(db, project.id, "final"):
            return real
        raise HTTPException(status.HTTP_409_CONFLICT, "exported photos are locked until the final approval")
    raise HTTPException(status.HTTP_404_NOT_FOUND, "file not found")


@router.get("/file")
def photo_file(project_id: str, path: str = Query(min_length=1), user: CurrentUser = Depends(require_viewer),
               db: Session = Depends(get_db)):
    """A preview (anyone with access) or an exported file (the owner, or anyone after the final approval)."""
    project = _project(db, project_id)
    real = _allowed_file(db, project, path, user)
    if not os.path.isfile(real):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "file not found")
    return FileResponse(real, headers={"Cache-Control": "private, max-age=300"})


class ChoicesIn(BaseModel):
    photo: str = Field(default=ALL, description="a photo's SHA-256, or * for the whole project")
    changes: Dict[str, Any] = Field(description="field -> value; null takes a choice back")
    note: Optional[str] = Field(default=None, max_length=500)


@router.put("/choices")
def set_choices(project_id: str, body: ChoicesIn, user: CurrentUser = Depends(require_editor),
                db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Save choices. They apply the next time the steps run: ask for a revision, or restart a step."""
    _project(db, project_id)
    if not body.changes:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "nothing to change")
    try:
        for field, value in body.changes.items():
            photo_choices.record(db, project_id, body.photo, field, value, by=user.id, note=body.note)
    except (ValueError, TypeError, KeyError) as exc:
        db.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    db.add(Event(project_id=project_id, event_type="photo_choices_changed", to_state="CHANGED", by=user.email,
                 reason=f"{'project' if body.photo == ALL else body.photo[:12]}: " + ", ".join(body.changes)))
    db.commit()
    return {"choices": photo_choices.in_force(db, project_id),
            "applies": "the next time the steps run: ask for a revision, or restart a step"}


def _waiting_artifact(db: Session, project_id: str, gate: str) -> AgentOutput:
    task = _latest(db, project_id, GATES[gate])
    if task is None or not machine.is_awaiting_decision(db, task):
        raise HTTPException(status.HTTP_409_CONFLICT, f"the {gate} decision is not waiting for you")
    artifact = machine.gate_artifact(db, task)
    if artifact is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "there is nothing to decide on yet")
    return artifact


class RevisionIn(BaseModel):
    gate: Literal["plan", "edit", "final"]
    comment: str = Field(min_length=3, max_length=2000)
    redo: Optional[str] = Field(default=None, description="the step to go back to; see gates.<gate>.redo_steps")


@router.post("/revision")
def request_revision(project_id: str, body: RevisionIn, user: CurrentUser = Depends(require_owner),
                     db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Changes requested: the chosen step (and everything after it) runs again, with your choices."""
    _project(db, project_id)
    artifact = _waiting_artifact(db, project_id, body.gate)
    options = REDO[body.gate]
    redo_name = body.redo or next(iter(options))
    if redo_name not in options:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"go back to one of: {', '.join(options)}")
    try:
        machine.record_approval(
            db, project_id=project_id, approval_type=APPROVAL_TYPES[body.gate], artifact_ref=f"agent_outputs:{artifact.id}",
            artifact_version=machine.output_version(artifact), decision=ApprovalDecision.REQUEST_CHANGES,
            comments=body.comment, decided_by=user.id, redo_stage=options[redo_name],
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    machine.advance(db, project_id)
    return {"gate": body.gate, "redo": redo_name, "next": f"{redo_name} runs again, then the steps after it"}


class DecisionIn(BaseModel):
    gate: Literal["plan", "edit", "final"]
    decision: Literal["APPROVE", "REJECT"]
    comment: Optional[str] = Field(default=None, max_length=2000)


@router.post("/decision")
def decide(project_id: str, body: DecisionIn, user: CurrentUser = Depends(require_owner),
           db: Session = Depends(get_db)) -> Dict[str, Any]:
    _project(db, project_id)
    artifact = _waiting_artifact(db, project_id, body.gate)
    if body.decision == "REJECT" and not (body.comment or "").strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "say why it is rejected")
    try:
        approval = machine.record_approval(
            db, project_id=project_id, approval_type=APPROVAL_TYPES[body.gate], artifact_ref=f"agent_outputs:{artifact.id}",
            artifact_version=machine.output_version(artifact), decision=ApprovalDecision(body.decision),
            comments=body.comment, decided_by=user.id,
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    machine.advance(db, project_id)
    return {"gate": body.gate, "decision": approval.decision.value, "artifact_version": approval.artifact_version}


@router.get("/download")
def download(project_id: str, user: CurrentUser = Depends(require_viewer), db: Session = Depends(get_db)):
    """The delivery ZIP: only after your final approval, once delivery has made it."""
    _project(db, project_id)
    if not _approved(db, project_id, "final"):
        raise HTTPException(status.HTTP_409_CONFLICT, "locked until the owner gives the final approval")
    out = _output(db, project_id, WorkflowStage.PHOTO_DELIVERY)
    path = (out.output_json or {}).get("delivery_zip_path") if out else None
    if not path or not os.path.isfile(path):
        raise HTTPException(status.HTTP_409_CONFLICT, "the delivery is not ready yet")
    return FileResponse(path, media_type="application/zip", filename=os.path.basename(path))
