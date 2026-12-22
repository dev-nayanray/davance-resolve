"""Shots: Agent 3's shot check per clip, a person's good / bad label, and how often the two agree.

The agreement report is how Agent 3 is tested against the owner's own judgement: label clips, and the report
counts where Agent 3 kept a clip you called bad or rejected one you called good. A clip Agent 3 marked "check"
is listed apart: it asked for a person's eye, so it is neither a hit nor a miss.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth.rbac import CurrentUser, require_editor, require_viewer
from app.db.base import get_db
from app.db.models import AgentOutput, Event, Project, ShotLabel, Task
from app.media import preview
from app.workflow.stages import WorkflowStage

router = APIRouter(prefix="/projects/{project_id}/shots", tags=["shots"])
agreement_router = APIRouter(prefix="/shots", tags=["shots"])


def _project(db: Session, project_id: str) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "project not found")
    return project


def latest_analysis(db: Session, project_id: str) -> Optional[AgentOutput]:
    task = (
        db.query(Task)
        .filter(Task.project_id == project_id, Task.stage == int(WorkflowStage.FOOTAGE_ANALYSIS), Task.output_id.isnot(None))
        .order_by(Task.created_at.desc(), Task.id.desc())
        .first()
    )
    return db.get(AgentOutput, task.output_id) if task else None


def current_labels(db: Session, project_ids: List[str]) -> Dict[tuple, ShotLabel]:
    """The newest label per (project, clip); a CLEARED label means none."""
    latest: Dict[tuple, ShotLabel] = {}
    rows = db.query(ShotLabel).filter(ShotLabel.project_id.in_(project_ids)).order_by(ShotLabel.created_at, ShotLabel.id)
    for row in rows:
        latest[(row.project_id, row.sha256)] = row
    return {key: row for key, row in latest.items() if row.label != "CLEARED"}


def agreement(pairs: List[Dict[str, Any]]) -> Dict[str, Any]:
    """pairs: {verdict, label, name, ...}. Counts per verdict and label, agreement on keep/reject, and the misses."""
    table = {v: {"GOOD": 0, "BAD": 0} for v in ("keep", "check", "reject", "none")}
    for p in pairs:
        table[p["verdict"] if p["verdict"] in table else "none"][p["label"]] += 1
    decided = table["keep"]["GOOD"] + table["keep"]["BAD"] + table["reject"]["GOOD"] + table["reject"]["BAD"]
    agreed = table["keep"]["GOOD"] + table["reject"]["BAD"]
    return {
        "labelled": len(pairs),
        "table": table,
        "decided_by_agent": decided,
        "agreed": agreed,
        "agreement": round(agreed / decided, 3) if decided else None,
        "kept_but_you_said_bad": [p for p in pairs if p["verdict"] == "keep" and p["label"] == "BAD"],
        "rejected_but_you_said_good": [p for p in pairs if p["verdict"] == "reject" and p["label"] == "GOOD"],
        "check": [p for p in pairs if p["verdict"] == "check"],
        "target": 100,
    }


def _frame(project: Project, item: Dict[str, Any]) -> Optional[str]:
    source = item.get("file_path")
    if not project.root_path or not preview.allowed(source, project):
        return None
    duration = float((item.get("duration_seconds") or {}).get("value") or 0)
    target = os.path.join(project.root_path, preview.PREVIEW_FOLDER, f"shot-{item['sha256'][:16]}.jpg")
    path = preview._ffmpeg_frame(source, duration / 2, target)
    return preview.sign(path) if path and preview.allowed(path, project) else None


class ShotRow(BaseModel):
    sha256: str
    file_name: str
    duration_seconds: float
    resolution: str
    camera: Optional[str]
    profile: Optional[str]
    verdict: Optional[str]
    score: Optional[float]
    reasons: List[str]
    measures: Optional[Dict[str, Any]]
    near_duplicate_of: Optional[str]
    frame_url: Optional[str]
    label: Optional[str]
    label_note: Optional[str]
    labelled_at: Optional[str]


class ShotsOut(BaseModel):
    project_id: str
    project_name: str
    analysed_at: Optional[str]
    output_id: Optional[int]
    shots: List[ShotRow]
    agreement: Dict[str, Any]


def _pair(row: ShotRow, project: Project) -> Dict[str, Any]:
    return {"project_id": project.id, "project_name": project.name, "sha256": row.sha256, "name": row.file_name,
            "verdict": row.verdict or "none", "label": row.label, "reasons": row.reasons, "note": row.label_note}


def _rows(db: Session, project: Project, with_frames: bool = True) -> tuple[Optional[AgentOutput], List[ShotRow]]:
    output = latest_analysis(db, project.id)
    labels = current_labels(db, [project.id])
    rows: List[ShotRow] = []
    for item in (output.output_json or {}).get("media_inventory", []) if output else []:
        quality = item.get("quality") or {}
        cam = item.get("camera") or {}
        label = labels.get((project.id, item["sha256"]))
        width, height = (item.get("width") or {}).get("value") or 0, (item.get("height") or {}).get("value") or 0
        rows.append(ShotRow(
            sha256=item["sha256"], file_name=os.path.basename(item.get("file_path", "")),
            duration_seconds=float((item.get("duration_seconds") or {}).get("value") or 0),
            resolution=f"{width}x{height}", camera=cam.get("camera"), profile=cam.get("profile"),
            verdict=quality.get("verdict"), score=quality.get("score"), reasons=quality.get("reasons") or [],
            measures=quality.get("measures"), near_duplicate_of=item.get("near_duplicate_of"),
            frame_url=_frame(project, item) if with_frames else None,
            label=label.label if label else None, label_note=label.note if label else None,
            labelled_at=label.created_at.isoformat() if label else None,
        ))
    return output, rows


@router.get("", response_model=ShotsOut)
def list_shots(project_id: str, user: CurrentUser = Depends(require_viewer), db: Session = Depends(get_db)):
    project = _project(db, project_id)
    output, rows = _rows(db, project)
    return ShotsOut(
        project_id=project.id, project_name=project.name,
        analysed_at=output.created_at.isoformat() if output else None, output_id=output.id if output else None,
        shots=rows, agreement=agreement([_pair(r, project) for r in rows if r.label]),
    )


class LabelIn(BaseModel):
    label: Optional[Literal["GOOD", "BAD"]] = None  # None takes the label back
    note: Optional[str] = Field(default=None, max_length=1000)


@router.post("/{sha256}/label", response_model=ShotRow)
def label_shot(project_id: str, sha256: str, body: LabelIn, user: CurrentUser = Depends(require_editor), db: Session = Depends(get_db)):
    project = _project(db, project_id)
    _, rows = _rows(db, project, with_frames=False)
    row = next((r for r in rows if r.sha256 == sha256), None)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "this clip is not in the latest footage analysis")
    label = body.label or "CLEARED"
    db.add(ShotLabel(project_id=project_id, sha256=sha256, label=label, note=(body.note or "").strip() or None,
                     agent_verdict=row.verdict, labelled_by=user.id))
    db.add(Event(project_id=project_id, event_type="shot_labelled", to_state=label, by=user.email,
                 reason=f"{row.file_name}: {label.lower()} (Agent 3 said {row.verdict or 'nothing'})"))
    db.commit()
    _, rows = _rows(db, project, with_frames=False)
    return next(r for r in rows if r.sha256 == sha256)


@agreement_router.get("/agreement")
def all_projects_agreement(user: CurrentUser = Depends(require_viewer), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Agent 3 against your labels, across every project (the ~100-shot test)."""
    pairs: List[Dict[str, Any]] = []
    project_ids = [pid for (pid,) in db.query(ShotLabel.project_id).distinct()]
    for project in db.query(Project).filter(Project.id.in_(project_ids)).all() if project_ids else []:
        _, rows = _rows(db, project, with_frames=False)
        pairs += [_pair(r, project) for r in rows if r.label]
    return agreement(pairs)
