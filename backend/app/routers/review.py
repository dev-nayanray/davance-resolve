"""Review page (Agent 12): the publishing package, the audience report, your changes, revisions and decisions.

- Everyone with access sees the package, the audience report (estimates), the versions and what changed between them.
- Editors and the owner can change the package by hand (manual override): title, description, tags, chapter names,
  words titles must have or avoid, keywords to add or leave out. Changes are kept and used on every later run of
  the SEO step, until cleared.
- Only the owner decides: request a revision (the SEO step runs again with the changes), reject, or approve the
  package and then publishing. Download of the delivery zip and "manually delivered" stay locked until approved.
"""
from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth.rbac import CurrentUser, require_editor, require_owner, require_viewer
from app.db.base import get_db
from app.db.models import AgentOutput, Approval, ApprovalDecision, Event, Project, Publication, Task
from app.publishing import changes as package_changes
from app.publishing.compare import compare_packages
from app.publishing.guards import NotApproved, approved_package, approved_publish
from app.workflow import machine
from app.workflow.stages import WorkflowStage
from app.workflow.states import TaskStatus

router = APIRouter(prefix="/projects/{project_id}/review", tags=["review"])

GATES = {"package": WorkflowStage.PACKAGE_APPROVAL, "publish": WorkflowStage.PUBLISH_APPROVAL}


def _project(db: Session, project_id: str) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "project not found")
    return project


def _tasks(db: Session, project_id: str, stage: WorkflowStage) -> List[Task]:
    return (db.query(Task).filter(Task.project_id == project_id, Task.stage == int(stage))
            .order_by(Task.created_at.desc(), Task.id.desc()).all())


def _output(db: Session, task: Optional[Task]) -> Optional[AgentOutput]:
    return db.get(AgentOutput, task.output_id) if task is not None and task.output_id else None


def _gate(db: Session, project_id: str, name: str, user: CurrentUser) -> Dict[str, Any]:
    tasks = _tasks(db, project_id, GATES[name])
    task = tasks[0] if tasks else None
    artifact = machine.gate_artifact(db, task) if task is not None else None
    decisions = (db.query(Approval).filter(Approval.project_id == project_id, Approval.approval_type == name)
                 .order_by(Approval.decided_at.desc(), Approval.id.desc()).limit(20).all())
    return {
        "status": task.status.value if task else None,
        "task_id": task.id if task else None,
        "waiting": bool(task is not None and artifact is not None and machine.is_awaiting_decision(db, task)),
        "artifact_ref": f"agent_outputs:{artifact.id}" if artifact else None,
        "artifact_version": machine.output_version(artifact) if artifact else None,
        "decisions": [{"decision": a.decision.value, "comments": a.comments, "artifact_ref": a.artifact_ref,
                       "artifact_version": a.artifact_version, "decided_by": a.decided_by,
                       "decided_at": a.decided_at.isoformat() if a.decided_at else None} for a in decisions],
        "you_can_decide": user.is_owner,
    }


def _delivery(db: Session, project_id: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    try:
        approved_package(db, project_id)
        out["download"] = {"allowed": True, "why": "the owner approved this package"}
    except NotApproved as exc:
        out["download"] = {"allowed": False, "why": str(exc)}
    try:
        approved_publish(db, project_id)
        out["mark_delivered"] = {"allowed": True, "why": "the owner approved publishing"}
    except NotApproved as exc:
        out["mark_delivered"] = {"allowed": False, "why": str(exc)}
    pubs = db.query(Publication).filter(Publication.project_id == project_id).order_by(Publication.created_at).all()
    out["publications"] = [{"platform": p.platform, "status": p.publish_status.value,
                            "published_at": p.published_at.isoformat() if p.published_at else None} for p in pubs]
    out["uploads"] = "nothing is uploaded by this system: no platform account is connected"
    return out


@router.get("")
def get_review(project_id: str, user: CurrentUser = Depends(require_viewer), db: Session = Depends(get_db)) -> Dict[str, Any]:
    project = _project(db, project_id)
    seo_tasks = _tasks(db, project_id, WorkflowStage.SEO)
    current = next((t for t in seo_tasks if t.status in (TaskStatus.SUCCEEDED, TaskStatus.APPROVED) and t.output_id), None)
    package = _output(db, current)
    platform_task = next((t for t in _tasks(db, project_id, WorkflowStage.SOCIAL_PUBLISHING_PACKAGE)
                          if t.status in (TaskStatus.SUCCEEDED, TaskStatus.APPROVED) and t.output_id), None)
    platform = _output(db, platform_task)
    versions = []
    for task in seo_tasks:
        out = _output(db, task)
        versions.append({"task_id": task.id, "version": task.input_version, "status": task.status.value,
                         "created_at": task.created_at.isoformat() if task.created_at else None,
                         "title": ((out.output_json or {}).get("chosen_title") if out else None),
                         "changes_applied": ((out.output_json or {}).get("changes_applied") if out else None) or [],
                         "has_output": out is not None})
    newest = seo_tasks[0] if seo_tasks else None
    return {
        "project": {"id": project.id, "name": project.name, "status": project.status.value},
        "package": package.output_json if package else None,
        "package_task": {"task_id": current.id, "version": current.input_version, "status": current.status.value} if current else None,
        "seo_step": {"status": newest.status.value, "version": newest.input_version} if newest else None,
        "platform_packages": [
            {k: p.get(k) for k in ("platform", "title", "description", "tags", "hashtags", "aspect_ratio")}
            for p in ((platform.output_json or {}).get("platform_packages") or [])
        ] if platform else [],
        "gates": {name: _gate(db, project_id, name, user) for name in GATES},
        "versions": versions,
        "changes": package_changes.listing(db, project_id),
        "history": package_changes.history(db, project_id),
        "delivery": _delivery(db, project_id),
        "you": {"role": user.role, "can_change": user.role in ("owner", "editor"), "can_decide": user.is_owner},
    }


class ChangesIn(BaseModel):
    """Only the fields sent change. An empty value takes your change back."""

    title: Optional[str] = Field(default=None, max_length=100)
    description: Optional[str] = Field(default=None, max_length=5000)
    tags: Optional[List[str]] = Field(default=None, max_length=60)
    chapter_titles: Optional[Dict[str, str]] = Field(default=None, description="section id → your chapter name")
    require_words: Optional[List[str]] = Field(default=None, max_length=10)
    avoid_words: Optional[List[str]] = Field(default=None, max_length=30)
    add_keywords: Optional[List[str]] = Field(default=None, max_length=30)
    remove_keywords: Optional[List[str]] = Field(default=None, max_length=30)
    note: Optional[str] = Field(default=None, max_length=500)


def _record(db: Session, project_id: str, body: ChangesIn, by: int, revision: bool) -> List[str]:
    sent = body.model_dump(exclude_unset=True)
    note = sent.pop("note", None)
    names: List[str] = []
    for field, value in sent.items():
        if field == "chapter_titles":
            for section, name in (value or {}).items():
                if not section or len(section) > 64 or len(name or "") > 100:
                    raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "a chapter name needs its section and at most 100 characters")
                package_changes.record(db, project_id, "chapter_title", name, key=section, by=by, note=note, revision=revision)
                names.append(f"chapter {section}")
            continue
        if isinstance(value, list) and any(len(str(v)) > 100 for v in value):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{field}: each item at most 100 characters")
        package_changes.record(db, project_id, field, value, by=by, note=note, revision=revision)
        names.append(field)
    return names


@router.put("/changes")
def set_changes(project_id: str, body: ChangesIn, user: CurrentUser = Depends(require_editor),
                db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Your changes to the package (manual override). They apply the next time the SEO step runs."""
    _project(db, project_id)
    names = _record(db, project_id, body, user.id, revision=False)
    if not names:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "nothing to change")
    db.add(Event(project_id=project_id, event_type="package_changed", to_state="CHANGED", by=user.email,
                 reason="changed: " + ", ".join(names)))
    db.commit()
    return {"changes": package_changes.listing(db, project_id),
            "applies": "the next time the SEO step runs: the owner asks for a revision, or restarts the SEO step"}


class RevisionIn(ChangesIn):
    comment: str = Field(min_length=3, max_length=2000, description="what should change, in your words")


def _waiting(db: Session, project_id: str) -> tuple[str, Task, AgentOutput]:
    for name in ("publish", "package"):
        tasks = _tasks(db, project_id, GATES[name])
        if tasks and machine.is_awaiting_decision(db, tasks[0]):
            artifact = machine.gate_artifact(db, tasks[0])
            if artifact is not None:
                return name, tasks[0], artifact
    raise HTTPException(status.HTTP_409_CONFLICT, "no package is waiting for your decision")


@router.post("/revision")
def request_revision(project_id: str, body: RevisionIn, user: CurrentUser = Depends(require_owner),
                     db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Ask for a revision: your changes are saved, the decision is "changes requested", and the SEO step runs again."""
    _project(db, project_id)
    gate, _, artifact = _waiting(db, project_id)
    fields = ChangesIn(**body.model_dump(exclude_unset=True, exclude={"comment"}))
    names = _record(db, project_id, fields, user.id, revision=True)
    try:
        machine.record_approval(
            db, project_id=project_id, approval_type=gate, artifact_ref=f"agent_outputs:{artifact.id}",
            artifact_version=machine.output_version(artifact), decision=ApprovalDecision.REQUEST_CHANGES,
            comments=body.comment, decided_by=user.id, redo_stage=WorkflowStage.SEO,
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    machine.advance(db, project_id)
    return {"requested_on": gate, "changes_sent": names,
            "next": "the SEO step runs again with your changes; then the platform packages; then it waits for you"}


class DecisionIn(BaseModel):
    gate: Literal["package", "publish"]
    decision: Literal["APPROVE", "REJECT"]
    comment: Optional[str] = Field(default=None, max_length=2000)


@router.post("/decision")
def decide(project_id: str, body: DecisionIn, user: CurrentUser = Depends(require_owner),
           db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Approve or reject the package (or publishing) as it is now. To ask for changes, request a revision."""
    _project(db, project_id)
    tasks = _tasks(db, project_id, GATES[body.gate])
    if not tasks or not machine.is_awaiting_decision(db, tasks[0]):
        raise HTTPException(status.HTTP_409_CONFLICT, f"the {body.gate} decision is not waiting for you")
    artifact = machine.gate_artifact(db, tasks[0])
    if artifact is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "there is no package to decide on yet")
    if body.decision == "REJECT" and not (body.comment or "").strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "say why it is rejected")
    try:
        approval = machine.record_approval(
            db, project_id=project_id, approval_type=body.gate, artifact_ref=f"agent_outputs:{artifact.id}",
            artifact_version=machine.output_version(artifact), decision=ApprovalDecision(body.decision),
            comments=body.comment, decided_by=user.id,
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    machine.advance(db, project_id)
    return {"gate": body.gate, "decision": approval.decision.value, "artifact_ref": approval.artifact_ref,
            "artifact_version": approval.artifact_version}


@router.get("/compare")
def compare(project_id: str, a: str = Query(description="one SEO step task id"), b: str = Query(description="another"),
            user: CurrentUser = Depends(require_viewer), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Two versions of the package side by side. The older one is "before"."""
    _project(db, project_id)
    first, second = db.get(Task, a), db.get(Task, b)
    for task in (first, second):
        if task is None or task.project_id != project_id or task.stage != int(WorkflowStage.SEO):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "version not found")
    before, after = sorted((first, second), key=lambda t: (t.created_at, t.id))
    outputs = [_output(db, t) for t in (before, after)]
    if any(o is None for o in outputs):
        raise HTTPException(status.HTTP_409_CONFLICT, "a version has no package yet")
    return {"before": {"task_id": before.id, "version": before.input_version},
            "after": {"task_id": after.id, "version": after.input_version},
            **compare_packages(outputs[0].output_json or {}, outputs[1].output_json or {})}
