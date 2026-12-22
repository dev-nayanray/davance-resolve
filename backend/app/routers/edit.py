"""The edit: Agent 4's timelines, your changes to them, and how two versions differ.

A change (a clip's role, the section it belongs to, the part of it to use) is stored per clip and applied every
time the editing plan is made again, so it survives a rerun. Making the plan again is the owner's restart of the
editing plan step (POST /projects/{id}/restart), as for every other step: nothing here reruns an agent.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.orm import Session

from app.auth.rbac import CurrentUser, require_editor, require_viewer
from app.db.base import get_db
from app.db.models import AgentOutput, EditChange, Event, Project, Task
from app.editing.changes import in_force
from app.editing.compare import compare_edits, compare_grades
from app.grading.grade import DEFAULT_LOOK, LOOKS
from app.routers.shots import latest_analysis
from app.workflow.stages import WorkflowStage

router = APIRouter(prefix="/projects/{project_id}/edit", tags=["edit"])


def _project(db: Session, project_id: str) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "project not found")
    return project


def _outputs(db: Session, project_id: str, stage: WorkflowStage) -> List[AgentOutput]:
    """Every stored output of one step, oldest first: version 1 is the first."""
    tasks = (
        db.query(Task)
        .filter(Task.project_id == project_id, Task.stage == int(stage), Task.output_id.isnot(None))
        .order_by(Task.created_at, Task.id)
        .all()
    )
    outputs = [db.get(AgentOutput, t.output_id) for t in tasks]
    return [o for o in outputs if o is not None]


def _edit_of(output: AgentOutput) -> Optional[Dict[str, Any]]:
    edit = ((output.output_json or {}).get("editing_blueprint") or {}).get("edit")
    return edit if isinstance(edit, dict) else None


def _grade_of(output: AgentOutput) -> Optional[Dict[str, Any]]:
    grade = ((output.output_json or {}).get("color_correction_plan") or {}).get("grade")
    return grade if isinstance(grade, dict) else None


def _clips(db: Session, project_id: str) -> List[Dict[str, Any]]:
    analysis = latest_analysis(db, project_id)
    rows = []
    for item in (analysis.output_json or {}).get("media_inventory", []) if analysis else []:
        speech = item.get("speech") or {}
        rows.append({
            "sha256": item["sha256"], "file_name": os.path.basename(item.get("file_path", "")),
            "duration_seconds": float((item.get("duration_seconds") or {}).get("value") or 0),
            "speech": speech.get("value"), "speech_detail": speech.get("detail"),
            "camera": (item.get("camera") or {}).get("camera"),
        })
    return rows


@router.get("")
def get_edit(project_id: str, user: CurrentUser = Depends(require_viewer), db: Session = Depends(get_db)) -> Dict[str, Any]:
    project = _project(db, project_id)
    plans = _outputs(db, project_id, WorkflowStage.EDITING_PLAN)
    versions = [
        {"version": n, "output_id": o.id, "made_at": o.created_at.isoformat(), "has_edit": _edit_of(o) is not None,
         "changes_applied": len((_edit_of(o) or {}).get("overrides_applied") or []),
         "main_seconds": ((_edit_of(o) or {}).get("main") or {}).get("seconds")}
        for n, o in enumerate(plans, start=1)
    ]
    timelines = _outputs(db, project_id, WorkflowStage.RESOLVE_TIMELINE)
    grades = _outputs(db, project_id, WorkflowStage.COLOR)
    latest_timeline = ((timelines[-1].output_json or {}).get("final_report") or {}) if timelines else {}
    sections = [{"id": s["id"], "title": s.get("title")} for s in ((_edit_of(plans[-1]) or {}).get("sections") or [])] if plans else []
    return {
        "project_id": project.id,
        "project_name": project.name,
        "edit": _edit_of(plans[-1]) if plans else None,
        "version": len(plans),
        "versions": versions,
        "sections": sections,
        "changes": in_force(db, project_id),
        "clips": _clips(db, project_id),
        "timelines": {
            "version": latest_timeline.get("version"),
            "items": [{k: t.get(k) for k in ("kind", "name", "aspect", "seconds", "video_clips", "v1_clips", "v2_clips",
                                              "dissolves", "otio_path")} for t in latest_timeline.get("timelines") or []],
            "mode": latest_timeline.get("mode"),
            "resolve_verified": latest_timeline.get("resolve_verified"),
        },
        "grade": _grade_of(grades[-1]) if grades else None,
        "look": {"current": (project.brief or {}).get("look") or DEFAULT_LOOK, "lut": (project.brief or {}).get("look_lut"),
                 "choices": [{"id": k, "title": v["title"], "about": v["about"]} for k, v in LOOKS.items()]},
        "grade_versions": [{"version": n, "output_id": o.id, "made_at": o.created_at.isoformat()}
                           for n, o in enumerate(grades, start=1)],
    }


class ChangeIn(BaseModel):
    role: Optional[Literal["A_ROLL", "B_ROLL", "EXCLUDE"]] = None
    panel: Optional[str] = Field(default=None, max_length=64)
    in_seconds: Optional[float] = Field(default=None, ge=0)
    out_seconds: Optional[float] = Field(default=None, gt=0)
    note: Optional[str] = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def _something(self) -> "ChangeIn":
        if self.role is None and self.panel is None and self.in_seconds is None and self.out_seconds is None:
            raise ValueError("say what to change: a role, a section, or the part of the clip to use")
        if self.in_seconds is not None and self.out_seconds is not None and self.out_seconds <= self.in_seconds:
            raise ValueError("the end of the part to use must come after its start")
        return self


@router.put("/changes/{sha256}")
def set_change(project_id: str, sha256: str, body: ChangeIn, user: CurrentUser = Depends(require_editor),
               db: Session = Depends(get_db)) -> Dict[str, Any]:
    _project(db, project_id)
    clip = next((c for c in _clips(db, project_id) if c["sha256"] == sha256), None)
    if clip is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "this clip is not in the latest footage analysis")
    plans = _outputs(db, project_id, WorkflowStage.EDITING_PLAN)
    section_ids = {s["id"] for s in ((_edit_of(plans[-1]) or {}).get("sections") or [])} if plans else set()
    if body.panel is not None and body.panel not in section_ids:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"no section {body.panel!r} in the current edit; sections: {', '.join(sorted(section_ids)) or 'none yet'}")
    duration = clip["duration_seconds"]
    for name, value in (("start", body.in_seconds), ("end", body.out_seconds)):
        if value is not None and duration and value > duration + 0.01:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                                f"the {name} ({value:g} s) is past the end of the clip ({duration:g} s)")
    # A change adds to the one in force: setting a section keeps the role you set before.
    current = in_force(db, project_id).get(sha256) or {}
    merged = {key: getattr(body, key) if getattr(body, key) is not None else current.get(key)
              for key in ("role", "panel", "in_seconds", "out_seconds")}
    if merged["in_seconds"] is not None and merged["out_seconds"] is not None and merged["out_seconds"] <= merged["in_seconds"]:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "the end of the part to use must come after its start")
    db.add(EditChange(project_id=project_id, sha256=sha256, **merged,
                      note=(body.note or "").strip() or current.get("note"), cleared=False, changed_by=user.id))
    parts = [f"role {body.role}" if body.role else "", f"section {body.panel}" if body.panel else "",
             f"use {body.in_seconds or 0:g}-{body.out_seconds if body.out_seconds is not None else duration:g} s"
             if body.in_seconds is not None or body.out_seconds is not None else ""]
    db.add(Event(project_id=project_id, event_type="edit_changed", to_state=body.role or "CHANGED", by=user.email,
                 reason=f"{clip['file_name']}: " + ", ".join(p for p in parts if p)))
    db.commit()
    return {"sha256": sha256, "change": in_force(db, project_id).get(sha256),
            "applies": "the next time the editing plan is made (owner: restart the editing plan step)"}


@router.delete("/changes/{sha256}")
def clear_change(project_id: str, sha256: str, user: CurrentUser = Depends(require_editor),
                 db: Session = Depends(get_db)) -> Dict[str, Any]:
    _project(db, project_id)
    if sha256 not in in_force(db, project_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no change in force for this clip")
    db.add(EditChange(project_id=project_id, sha256=sha256, cleared=True, changed_by=user.id))
    db.add(Event(project_id=project_id, event_type="edit_changed", to_state="CLEARED", by=user.email,
                 reason=f"change taken back for clip {sha256[:12]}"))
    db.commit()
    return {"sha256": sha256, "change": None}


@router.get("/compare")
def compare(project_id: str, a: int = Query(ge=1, description="older version number"),
            b: int = Query(ge=1, description="newer version number"),
            user: CurrentUser = Depends(require_viewer), db: Session = Depends(get_db)) -> Dict[str, Any]:
    _project(db, project_id)
    plans = _outputs(db, project_id, WorkflowStage.EDITING_PLAN)
    if a > len(plans) or b > len(plans):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"there are {len(plans)} edit version(s)")
    ea, eb = _edit_of(plans[a - 1]), _edit_of(plans[b - 1])
    if ea is None or eb is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "a version made before edits were recorded cannot be compared")
    grades = _outputs(db, project_id, WorkflowStage.COLOR)
    grade = compare_grades(_grade_of(grades[-2]), _grade_of(grades[-1])) if len(grades) >= 2 else None
    return {"a": a, "b": b, "edit": compare_edits(ea, eb), "grade": grade,
            "grade_note": None if grade else "one grade so far: nothing to compare"}


class LookIn(BaseModel):
    look: Literal["natural", "warm_documentary", "cool", "high_contrast"]
    look_lut: Optional[str] = Field(default=None, max_length=128, description="a creative .cube in the LUT folder, for node 3")


@router.put("/look")
def set_look(project_id: str, body: LookIn, user: CurrentUser = Depends(require_editor),
             db: Session = Depends(get_db)) -> Dict[str, Any]:
    """The look Agent 6 uses the next time the colour step runs (owner: restart the colour step)."""
    project = _project(db, project_id)
    lut = (body.look_lut or "").strip() or None
    if lut and (os.path.basename(lut) != lut or not lut.lower().endswith(".cube")):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "give the file name of a .cube in the LUT folder")
    brief = dict(project.brief or {})
    brief["look"], brief["look_lut"] = body.look, lut
    project.brief = brief
    db.add(Event(project_id=project_id, event_type="look_changed", to_state=body.look, by=user.email,
                 reason=f"look {LOOKS[body.look]['title']}" + (f", creative LUT {lut}" if lut else "")))
    db.commit()
    return {"look": body.look, "look_lut": lut, "applies": "the next time the colour step runs"}
