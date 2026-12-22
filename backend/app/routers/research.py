"""Research: sources, reports, reviews of findings, the owner's decision, export, and the research library.

Editors and the owner add sources, run reports and review findings. Only the owner approves a report,
and only an approved report reaches the agents. Nothing is deleted: sources are edited, reports are
new versions, and a decided report no longer changes.
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.auth.rbac import CurrentUser, require_editor, require_owner, require_viewer
from app.config import get_settings
from app.db.base import get_db
from app.db.models import Event, Project, ResearchReport, ResearchSource
from app.research import claims as claim_rules
from app.research import report as reports
from app.research.copyright import RESEARCH_LICENSES, USAGE, usage_for
from app.research.wikipedia import WikipediaError, fetch_article

router = APIRouter(prefix="/projects/{project_id}/research", tags=["research"])
library_router = APIRouter(prefix="/library", tags=["library"])

SOURCE_KINDS = ("web", "book", "article", "archive", "interview", "other")
SOURCE_CHECKS = ("UNCHECKED", "RELIABLE", "QUESTIONABLE")
MAX_TEXT = 200_000


def _project(db: Session, project_id: str) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "project not found")
    return project


def _event(db: Session, project_id: str, kind: str, user: CurrentUser, reason: str, to_state: Optional[str] = None) -> None:
    db.add(Event(project_id=project_id, event_type=kind, to_state=to_state, by=user.email, reason=reason[:2000]))


# ─── sources ──────────────────────────────────────────────────────────────


class SourceFields(BaseModel):
    name: Optional[str] = Field(default=None, max_length=300)
    reference: Optional[str] = Field(default=None, max_length=1000)
    publisher: Optional[str] = Field(default=None, max_length=300)
    kind: Optional[Literal["web", "book", "article", "archive", "interview", "other"]] = None
    researched_on: Optional[str] = None
    verification_status: Optional[Literal["UNCHECKED", "RELIABLE", "QUESTIONABLE"]] = None
    license_type: Optional[str] = Field(default=None, max_length=64)
    usage_restrictions: Optional[str] = Field(default=None, max_length=4000)
    attribution: Optional[str] = Field(default=None, max_length=500)
    notes: Optional[str] = Field(default=None, max_length=4000)
    text: Optional[str] = Field(default=None, max_length=MAX_TEXT)

    @field_validator("license_type")
    @classmethod
    def _licence(cls, value: Optional[str]) -> Optional[str]:
        if value in (None, ""):
            return None
        if value not in RESEARCH_LICENSES:
            raise ValueError(f"unknown licence {value!r}; choose one of the listed licences, or leave it empty")
        return value

    @field_validator("researched_on")
    @classmethod
    def _date(cls, value: Optional[str]) -> Optional[str]:
        if value in (None, ""):
            return None
        try:
            datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValueError("the research date must look like 2026-12-22") from exc
        return value


class NewSource(SourceFields):
    name: str = Field(min_length=1, max_length=300)
    reference: str = Field(min_length=1, max_length=1000)


class SourceOut(BaseModel):
    id: int
    name: str
    reference: str
    publisher: Optional[str]
    kind: str
    origin: str
    researched_on: Optional[str]
    verification_status: str
    license_type: Optional[str]
    usage: str
    usage_rule: str
    usage_restrictions: Optional[str]
    attribution: Optional[str]
    notes: Optional[str]
    text_chars: int
    text_preview: str
    text: Optional[str] = None
    created_at: str
    updated_at: str


def _source_out(row: ResearchSource, with_text: bool = False) -> SourceOut:
    usage = usage_for(row.license_type)
    return SourceOut(
        id=row.id, name=row.name, reference=row.reference, publisher=row.publisher, kind=row.kind, origin=row.origin,
        researched_on=row.researched_on.date().isoformat() if row.researched_on else None,
        verification_status=row.verification_status, license_type=row.license_type,
        usage=usage, usage_rule=USAGE[usage][1], usage_restrictions=row.usage_restrictions,
        attribution=row.attribution, notes=row.notes, text_chars=len(row.text or ""),
        text_preview=(row.text or "")[:240], text=row.text if with_text else None,
        created_at=row.created_at.isoformat(), updated_at=row.updated_at.isoformat(),
    )


def _apply(row: ResearchSource, fields: SourceFields) -> None:
    data = fields.model_dump(exclude_unset=True)
    for key, value in data.items():
        if key == "researched_on":
            if value:
                row.researched_on = datetime.fromisoformat(value).replace(tzinfo=timezone.utc)
            continue
        if key in ("name", "reference") and not (value or "").strip():
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"{key} cannot be empty")
        if key == "kind" and value is None:
            continue
        if key == "verification_status" and value is None:
            continue
        setattr(row, key, value.strip() if isinstance(value, str) and key != "text" else value)


class ReportRow(BaseModel):
    id: int
    version: int
    topic: Optional[str]
    status: str
    made_by: Optional[str]
    decision: Optional[str]
    summary: Optional[str]
    error: Optional[str]
    cost_usd: float
    created_at: str
    finished_at: Optional[str]


def _report_row(row: ResearchReport) -> ReportRow:
    return ReportRow(
        id=row.id, version=row.version, topic=(row.brief or {}).get("topic"), status=row.status, made_by=row.made_by,
        decision=row.decision, summary=(row.result or {}).get("summary"), error=row.error, cost_usd=row.cost_usd,
        created_at=row.created_at.isoformat(), finished_at=row.finished_at.isoformat() if row.finished_at else None,
    )


class ResearchOverview(BaseModel):
    project_id: str
    project_name: str
    wikipedia_enabled: bool
    licences: List[str]
    sources: List[SourceOut]
    reports: List[ReportRow]
    approved_report_id: Optional[int]


@router.get("", response_model=ResearchOverview)
def overview(project_id: str, user: CurrentUser = Depends(require_viewer), db: Session = Depends(get_db)):
    project = _project(db, project_id)
    sources = db.query(ResearchSource).filter(ResearchSource.project_id == project_id).order_by(ResearchSource.id).all()
    rows = db.query(ResearchReport).filter(ResearchReport.project_id == project_id).order_by(ResearchReport.version.desc()).all()
    approved = next((r.id for r in rows if r.decision == "APPROVED" and r.status == "DONE"), None)
    return ResearchOverview(
        project_id=project.id, project_name=project.name,
        wikipedia_enabled=get_settings().RESEARCH_WIKIPEDIA_ENABLED, licences=RESEARCH_LICENSES,
        sources=[_source_out(s) for s in sources], reports=[_report_row(r) for r in rows], approved_report_id=approved,
    )


@router.post("/sources", response_model=SourceOut, status_code=status.HTTP_201_CREATED)
def add_source(project_id: str, body: NewSource, user: CurrentUser = Depends(require_editor), db: Session = Depends(get_db)):
    _project(db, project_id)
    row = ResearchSource(project_id=project_id, origin="owner", created_by=user.id, kind=body.kind or "web")
    _apply(row, body)
    db.add(row)
    db.flush()
    _event(db, project_id, "research_source_added", user, f"source {row.id}: {row.name}")
    db.commit()
    return _source_out(row)


class WikipediaRequest(BaseModel):
    title: str = Field(min_length=1, max_length=300)


@router.post("/sources/wikipedia", response_model=SourceOut, status_code=status.HTTP_201_CREATED)
def add_wikipedia(project_id: str, body: WikipediaRequest, user: CurrentUser = Depends(require_editor), db: Session = Depends(get_db)):
    _project(db, project_id)
    try:
        fields = fetch_article(body.title)
    except WikipediaError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    row = ResearchSource(project_id=project_id, created_by=user.id, **fields)
    db.add(row)
    db.flush()
    _event(db, project_id, "research_source_added", user, f"source {row.id}: {row.name} (fetched from Wikipedia)")
    db.commit()
    return _source_out(row)


def _source(db: Session, project_id: str, source_id: int) -> ResearchSource:
    row = db.get(ResearchSource, source_id)
    if row is None or row.project_id != project_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "source not found")
    return row


@router.get("/sources/{source_id}", response_model=SourceOut)
def get_source(project_id: str, source_id: int, user: CurrentUser = Depends(require_viewer), db: Session = Depends(get_db)):
    return _source_out(_source(db, project_id, source_id), with_text=True)


@router.patch("/sources/{source_id}", response_model=SourceOut)
def edit_source(project_id: str, source_id: int, body: SourceFields, user: CurrentUser = Depends(require_editor), db: Session = Depends(get_db)):
    row = _source(db, project_id, source_id)
    before = row.verification_status
    _apply(row, body)
    changed = ", ".join(sorted(body.model_dump(exclude_unset=True))) or "nothing"
    _event(db, project_id, "research_source_edited", user, f"source {row.id}: {changed}"
           + (f"; checked {before} -> {row.verification_status}" if before != row.verification_status else ""))
    db.commit()
    db.refresh(row)
    return _source_out(row)


# ─── reports ──────────────────────────────────────────────────────────────


class NewReport(BaseModel):
    topic: str = Field(min_length=3, max_length=300)
    questions: List[str] = Field(default_factory=list, max_length=20)
    focus: List[Literal["history", "location", "nature", "science"]] = Field(default_factory=list)
    notes: Optional[str] = Field(default=None, max_length=4000)
    source_ids: List[int] = Field(default_factory=list)

    @field_validator("questions")
    @classmethod
    def _questions(cls, value: List[str]) -> List[str]:
        cleaned = [q.strip()[:500] for q in value if q and q.strip()]
        return cleaned


class ReportOut(ReportRow):
    brief: Dict[str, Any]
    result: Optional[Dict[str, Any]]
    decision_comment: Optional[str]
    decided_at: Optional[str]


def _report(db: Session, project_id: str, report_id: int) -> ResearchReport:
    row = db.get(ResearchReport, report_id)
    if row is None or row.project_id != project_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "report not found")
    return row


def _report_out(row: ResearchReport) -> ReportOut:
    return ReportOut(
        **_report_row(row).model_dump(), brief=row.brief or {}, result=row.result,
        decision_comment=row.decision_comment, decided_at=row.decided_at.isoformat() if row.decided_at else None,
    )


@router.post("/reports", response_model=ReportOut, status_code=status.HTTP_201_CREATED)
def start_report(project_id: str, body: NewReport, user: CurrentUser = Depends(require_editor), db: Session = Depends(get_db)):
    _project(db, project_id)
    known = {sid for (sid,) in db.query(ResearchSource.id).filter(ResearchSource.project_id == project_id)}
    if not known:
        raise HTTPException(status.HTTP_409_CONFLICT, "add at least one source before running a report")
    unknown = [sid for sid in body.source_ids if sid not in known]
    if unknown:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"these sources are not in this project: {unknown}")
    for _ in range(3):
        version = (db.query(func.max(ResearchReport.version)).filter(ResearchReport.project_id == project_id).scalar() or 0) + 1
        row = ResearchReport(project_id=project_id, version=version, brief=body.model_dump(), status="QUEUED", created_by=user.id)
        db.add(row)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            continue
        _event(db, project_id, "research_report_requested", user, f"research report v{version}: {body.topic}", to_state="QUEUED")
        db.commit()
        return _report_out(row)
    raise HTTPException(status.HTTP_409_CONFLICT, "another report was started at the same moment; try again")


@router.get("/reports/{report_id}", response_model=ReportOut)
def get_report(project_id: str, report_id: int, user: CurrentUser = Depends(require_viewer), db: Session = Depends(get_db)):
    return _report_out(_report(db, project_id, report_id))


class ClaimReview(BaseModel):
    review: Optional[Literal["VERIFIED", "WRONG"]] = None
    note: Optional[str] = Field(default=None, max_length=2000)


@router.post("/reports/{report_id}/claims/{claim_id}/review", response_model=ReportOut)
def review_claim(project_id: str, report_id: int, claim_id: str, body: ClaimReview,
                 user: CurrentUser = Depends(require_editor), db: Session = Depends(get_db)):
    row = _report(db, project_id, report_id)
    if row.status != "DONE":
        raise HTTPException(status.HTTP_409_CONFLICT, "the report is not finished")
    if row.decision:
        raise HTTPException(status.HTTP_409_CONFLICT, f"the report is {row.decision.lower()} and can no longer change; run a new version")
    if body.review == "WRONG" and not (body.note or "").strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "say why the finding is wrong")
    result = copy.deepcopy(row.result or {})
    claim = next((c for c in result.get("claims", []) if c["id"] == claim_id), None)
    if claim is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "finding not found")
    claim["review"] = body.review
    claim["review_note"] = (body.note or "").strip() or None
    claim["reviewed_by"] = user.email if body.review else None
    claim["reviewed_at"] = datetime.now(timezone.utc).isoformat() if body.review else None
    result["sections"] = claim_rules.sections(result["claims"])
    row.result = result
    flag_modified(row, "result")
    _event(db, project_id, "research_claim_reviewed", user,
           f"report v{row.version} {claim_id}: {body.review or 'review removed'}" + (f" ({claim['review_note']})" if claim["review_note"] else ""))
    db.commit()
    return _report_out(row)


class ReportDecision(BaseModel):
    decision: Literal["APPROVED", "REJECTED"]
    comment: Optional[str] = Field(default=None, max_length=4000)


@router.post("/reports/{report_id}/decision", response_model=ReportOut)
def decide(project_id: str, report_id: int, body: ReportDecision, user: CurrentUser = Depends(require_owner), db: Session = Depends(get_db)):
    project = _project(db, project_id)
    row = _report(db, project_id, report_id)
    if row.status != "DONE":
        raise HTTPException(status.HTTP_409_CONFLICT, "only a finished report can be decided")
    if row.decision:
        raise HTTPException(status.HTTP_409_CONFLICT, f"the report is already {row.decision.lower()}")
    if body.decision == "REJECTED" and not (body.comment or "").strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "say why the report is rejected")
    row.decision, row.decision_comment = body.decision, (body.comment or "").strip() or None
    row.decided_by, row.decided_at = user.id, datetime.now(timezone.utc)
    saved = reports.save_to_project(row, project) if body.decision == "APPROVED" else None
    _event(db, project_id, "research_report_decided", user,
           f"research report v{row.version}: {body.decision}" + (f" ({row.decision_comment})" if row.decision_comment else "")
           + (f"; saved as {saved}" if saved else ""), to_state=body.decision)
    db.commit()
    return _report_out(row)


@router.get("/reports/{report_id}/export", response_class=PlainTextResponse)
def export(project_id: str, report_id: int, user: CurrentUser = Depends(require_viewer), db: Session = Depends(get_db)):
    project = _project(db, project_id)
    row = _report(db, project_id, report_id)
    if row.status != "DONE":
        raise HTTPException(status.HTTP_409_CONFLICT, "the report is not finished")
    return PlainTextResponse(
        reports.markdown(row, project.name), media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="research_report_v{row.version:02d}.md"'},
    )


# ─── research library (all projects) ──────────────────────────────────────


class LibrarySource(BaseModel):
    project_id: str
    project_name: str
    id: int
    name: str
    reference: str
    publisher: Optional[str]
    license_type: Optional[str]
    usage: str
    verification_status: str


class LibraryFinding(BaseModel):
    project_id: str
    project_name: str
    report_id: int
    version: int
    claim_id: str
    text: str
    kind: str
    topic: str
    check: str
    review: Optional[str]


class ResearchLibrary(BaseModel):
    sources: List[LibrarySource]
    findings: List[LibraryFinding]


@library_router.get("/research", response_model=ResearchLibrary)
def research_library(
    q: str = Query(default="", max_length=200),
    kind: Optional[Literal["FACT", "INTERPRETATION", "LEGEND", "DISPUTED"]] = None,
    user: CurrentUser = Depends(require_viewer),
    db: Session = Depends(get_db),
):
    """Sources and approved findings across every project. Findings come only from approved reports."""
    names = dict(db.query(Project.id, Project.name).all())
    term = q.strip().lower()
    query = db.query(ResearchSource)
    if term:
        like = f"%{term}%"
        query = query.filter(or_(
            func.lower(ResearchSource.name).like(like), func.lower(ResearchSource.reference).like(like),
            func.lower(func.coalesce(ResearchSource.publisher, "")).like(like), func.lower(func.coalesce(ResearchSource.notes, "")).like(like),
        ))
    sources = [
        LibrarySource(project_id=s.project_id, project_name=names.get(s.project_id, "?"), id=s.id, name=s.name, reference=s.reference,
                      publisher=s.publisher, license_type=s.license_type, usage=usage_for(s.license_type), verification_status=s.verification_status)
        for s in query.order_by(ResearchSource.name).limit(200)
    ]
    findings: List[LibraryFinding] = []
    approved = db.query(ResearchReport).filter(ResearchReport.decision == "APPROVED", ResearchReport.status == "DONE").order_by(ResearchReport.id.desc())
    for report in approved:
        result = report.result or {}
        listed = {i for ids in (result.get("sections") or {}).values() for i in ids}
        for claim in result.get("claims", []):
            if claim["id"] not in listed or (kind and claim["kind"] != kind):
                continue
            if term and term not in claim["text"].lower():
                continue
            findings.append(LibraryFinding(
                project_id=report.project_id, project_name=names.get(report.project_id, "?"), report_id=report.id,
                version=report.version, claim_id=claim["id"], text=claim["text"], kind=claim["kind"], topic=claim["topic"],
                check=claim["check"], review=claim.get("review"),
            ))
            if len(findings) >= 300:
                break
    return ResearchLibrary(sources=sources, findings=findings)
