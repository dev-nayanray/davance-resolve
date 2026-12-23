"""Renders router — list, get, download, dispatch, post-render QC, delivery report.

Renders are produced at workflow stage 13 (Render). Each render has a
preset (youtube_16x9 / shorts_9x16 / master), a versioned filename, a
sha256, and a qc_status (set by post-render QC at stage 14).

The delivery report (PDF in 13_Reports/) is produced after the owner
approves the Final Render Approval (workflow stage 15).
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.agents.a07_post_render import is_silent_plan
from app.auth.rbac import CurrentUser, require_editor, require_owner, require_viewer
from app.config import get_settings
from app.db.base import get_db
from app.db.models import AgentOutput, Approval, Project, ProjectAsset, Render, RenderStatus, RightsState
from app.render.presets import PRESETS, get_preset, make_filename
from app.render.dispatcher import RenderDispatchError, RenderLifecycleError, cancel_render_lifecycle, dispatch_render, render_mode
from app.render.post_render_qc import post_render_qc
from app.render.delivery_report import generate_delivery_report

router = APIRouter(prefix="/projects/{project_id}/renders", tags=["renders"])


class RenderResponse(BaseModel):
    id: int
    preset: str
    filename: str
    file_path: str
    sha256: Optional[str] = None
    size: Optional[int] = None
    duration_seconds: Optional[float] = None
    width: Optional[int] = None
    height: Optional[int] = None
    fps: Optional[float] = None
    codec: Optional[str] = None
    version: int
    qc_status: Optional[str] = None
    status: str = "PENDING"
    progress_percent: float = 0.0
    error: Optional[str] = None
    resolve_job_id: Optional[str] = None
    idempotency_key: Optional[str] = None
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    created_at: str


class DispatchRenderRequest(BaseModel):
    preset: str = Field(default="youtube_16x9", description="youtube_16x9 | shorts_9x16 | master")
    # Mock-only overrides. Production Resolve dispatch rejects arbitrary
    # source/export paths and test-corruption flags in the dispatcher.
    source_clip_path: Optional[str] = None
    exports_root: Optional[str] = None
    produce_corrupt: bool = False
    produce_zero_frames: bool = False
    idempotency_key: Optional[str] = None


class DispatchRenderResponse(BaseModel):
    render_id: int
    filename: str
    file_path: str
    version: int
    preset: str
    status: str
    progress_percent: float = 0.0
    error: Optional[str] = None


class RunPostRenderQCRequest(BaseModel):
    render_id: int
    expected_duration: Optional[float] = None
    loudness_target_preset: Optional[str] = None


class RunPostRenderQCResponse(BaseModel):
    render_id: int
    qc_status: str
    delivery_readiness: str
    technical_errors: List[str]
    qc_report: List[Dict[str, Any]]


@router.get("", response_model=List[RenderResponse])
def list_renders(
    project_id: str,
    user: CurrentUser = Depends(require_viewer),
    db: Session = Depends(get_db),
):
    """List a project's renders."""
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "project not found")
    rows = db.query(Render).filter(Render.project_id == project_id).order_by(Render.created_at.desc()).all()
    return [_render_to_response(r) for r in rows]


@router.get("/{render_id}", response_model=RenderResponse)
def get_render(
    project_id: str,
    render_id: int,
    user: CurrentUser = Depends(require_viewer),
    db: Session = Depends(get_db),
):
    """Get a single render."""
    render = db.get(Render, render_id)
    if render is None or render.project_id != project_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "render not found")
    return _render_to_response(render)


@router.post("/dispatch", response_model=DispatchRenderResponse)
def dispatch(
    project_id: str,
    req: DispatchRenderRequest,
    user: CurrentUser = Depends(require_editor),
    db: Session = Depends(get_db),
):
    """Dispatch a render for the project with the given preset.

    In dev/test (APP_ENV != 'production'): uses the mock renderer (ffmpeg).
    In production: enqueues render_add_job + render_start to the Resolve
    Controller on the editing workstation.
    """
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "project not found")
    # The API may only render this project's own registered, cleared footage,
    # into this project's own folder.
    if req.source_clip_path:
        asset = (
            db.query(ProjectAsset)
            .filter(ProjectAsset.project_id == project_id, ProjectAsset.file_path == req.source_clip_path)
            .first()
        )
        if asset is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "source_clip_path is not one of this project's files")
        if asset.rights_state not in {RightsState.CLEARED, RightsState.CLEARED_WITH_ATTRIBUTION}:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "rights are not cleared for this file")
    if req.exports_root:
        root = os.path.realpath(project.root_path) if project.root_path else None
        target = os.path.realpath(req.exports_root)
        if root is None or not (target == root or target.startswith(root + os.sep)):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "exports_root must be inside the project folder")
    try:
        render = dispatch_render(
            db=db,
            task=None,
            project=project,
            preset_name=req.preset,
            source_clip_path=req.source_clip_path,
            exports_root=req.exports_root,
            produce_corrupt=req.produce_corrupt,
            produce_zero_frames=req.produce_zero_frames,
            idempotency_key=req.idempotency_key,
        )
    except RenderDispatchError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    except RenderLifecycleError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, f"render failed: {exc!r}")
    return DispatchRenderResponse(
        render_id=render.id,
        filename=render.filename,
        file_path=render.file_path,
        version=render.version,
        preset=render.preset,
        status=render.status.value,
        progress_percent=render.progress_percent,
        error=render.error,
    )


@router.post("/post_render_qc", response_model=RunPostRenderQCResponse)
def run_post_render_qc(
    project_id: str,
    req: RunPostRenderQCRequest,
    user: CurrentUser = Depends(require_editor),
    db: Session = Depends(get_db),
):
    """Run post-render QC on a rendered file.

    Runs the full post-render QC suite (black/freeze frames, audio sync,
    loudness, corrupt-file test, checksum) and records the qc_status on
    the render row.
    """
    render = db.get(Render, req.render_id)
    if render is None or render.project_id != project_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "render not found")
    if render.status != RenderStatus.COMPLETED:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"render is {render.status.value}; post-render QC requires a verified COMPLETED render",
        )
    if not os.path.isfile(render.file_path):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"render file not found: {render.file_path}")

    audio_output = (
        db.query(AgentOutput)
        .filter(AgentOutput.project_id == project_id, AgentOutput.agent_id == "A06")
        .order_by(AgentOutput.created_at.desc(), AgentOutput.id.desc())
        .first()
    )
    result = post_render_qc(
        file_path=render.file_path,
        preset_name=render.preset,
        expected_duration=req.expected_duration,
        loudness_target_preset=req.loudness_target_preset or render.preset,
        expect_silent=is_silent_plan(audio_output.output_json if audio_output else None),
    )

    # Update the render row with the QC status + render metadata.
    from app.db.models import QCStatus
    try:
        render.qc_status = QCStatus(result["qc_status"])
    except ValueError:
        render.qc_status = None
    # Verified render metadata is immutable here. QC records only its
    # status; it must not replace measured completion metadata with
    # partial/truthy values from a later probe.
    db.commit()
    db.refresh(render)

    return RunPostRenderQCResponse(
        render_id=render.id,
        qc_status=result["qc_status"],
        delivery_readiness=result["delivery_readiness"],
        technical_errors=result["technical_errors"],
        qc_report=result["qc_report"],
    )


def _render_to_response(r: Render) -> RenderResponse:
    return RenderResponse(
        id=r.id,
        preset=r.preset,
        filename=r.filename,
        file_path=r.file_path,
        sha256=r.sha256,
        size=r.size,
        duration_seconds=r.duration_seconds,
        width=r.width,
        height=r.height,
        fps=r.fps,
        codec=r.codec,
        version=r.version,
        qc_status=r.qc_status.value if r.qc_status else None,
        status=r.status.value if r.status else RenderStatus.PENDING.value,
        progress_percent=r.progress_percent or 0.0,
        error=r.error,
        resolve_job_id=r.resolve_job_id,
        idempotency_key=r.idempotency_key,
        started_at=r.started_at.isoformat() if r.started_at else None,
        completed_at=r.completed_at.isoformat() if r.completed_at else None,
        created_at=r.created_at.isoformat(),
    )


# ─── Delivery report ──────────────────────────────────────────────────────


class DeliveryReportResponse(BaseModel):
    report_path: str
    render_count: int
    approval_count: int


@router.post("/delivery_report", response_model=DeliveryReportResponse)
def generate_delivery(
    project_id: str,
    user: CurrentUser = Depends(require_owner),
    db: Session = Depends(get_db),
    output_path: Optional[str] = None,
):
    """Generate a delivery report PDF (owner-only).

    Summarizes the project, renders, post-render QC reports, rights report,
    and approval history into a PDF in 13_Reports/.
    """
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "project not found")

    renders = db.query(Render).filter(Render.project_id == project_id).order_by(Render.created_at).all()

    # Collect post-render QC reports from the A07 agent outputs (stage 14).
    qc_reports: Dict[int, Dict[str, Any]] = {}
    a07_outputs = (
        db.query(AgentOutput)
        .filter(AgentOutput.project_id == project_id, AgentOutput.agent_id == "A07")
        .order_by(AgentOutput.created_at.desc())
        .all()
    )
    for out in a07_outputs:
        # Find the render this QC report belongs to (match by file_path).
        out_json = out.output_json or {}
        report_path = (out_json.get("render_metadata") or {}).get("file_path") if isinstance(out_json, dict) else None
        for r in renders:
            if r.file_path == report_path:
                qc_reports[r.id] = {
                    "qc_report": out_json.get("qc_report", []),
                    "qc_status": out_json.get("qc_status", "—"),
                    "delivery_readiness": out_json.get("delivery_readiness", "—"),
                    "render_metadata": out_json.get("render_metadata") or {},
                }
                break

    # Rights report from A08.
    rights_output = (
        db.query(AgentOutput)
        .filter(AgentOutput.project_id == project_id, AgentOutput.agent_id == "A08")
        .order_by(AgentOutput.created_at.desc())
        .first()
    )
    rights_report = (rights_output.output_json or {}).get("rights_report", []) if rights_output else []

    # Editing plan from A03.
    a03_output = (
        db.query(AgentOutput)
        .filter(AgentOutput.project_id == project_id, AgentOutput.agent_id == "A03")
        .order_by(AgentOutput.created_at.desc())
        .first()
    )
    editing_plan = a03_output.output_json if a03_output else None

    # Approval history.
    approvals = db.query(Approval).filter(Approval.project_id == project_id).order_by(Approval.decided_at).all()

    if output_path is None and project.root_path:
        output_path = os.path.join(
            project.root_path, "13_Reports", f"delivery_{project.slug}.pdf"
        )
    if output_path is not None and project.root_path:
        reports_root = os.path.realpath(os.path.join(project.root_path, "13_Reports"))
        if os.path.commonpath([reports_root, os.path.realpath(output_path)]) != reports_root:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "delivery report output_path must be inside the project 13_Reports folder",
            )
    try:
        report_path = generate_delivery_report(
            project=project,
            renders=renders,
            qc_reports=qc_reports,
            rights_report=rights_report,
            approvals=approvals,
            editing_plan=editing_plan,
            output_path=output_path,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, f"report generation failed: {exc!r}")

    return DeliveryReportResponse(
        report_path=report_path,
        render_count=len(renders),
        approval_count=len(approvals),
    )


@router.get("/{render_id}/download")
def download_render(
    project_id: str,
    render_id: int,
    user: CurrentUser = Depends(require_viewer),
    db: Session = Depends(get_db),
):
    """Download a rendered file.

    The owner may download any verified render (to review it). Editors and viewers may download only after the owner
    approved the final render (409 before); until then they watch it through the page's preview.
    """
    from app.publishing.guards import final_render_approved

    render = db.get(Render, render_id)
    if render is None or render.project_id != project_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "render not found")
    if not user.is_owner and not final_render_approved(db, project_id):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "the final render has not been approved yet: only the owner can download it before that",
        )
    if render.status != RenderStatus.COMPLETED:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"render is {render.status.value}; only verified COMPLETED renders can be downloaded",
        )
    if not os.path.isfile(render.file_path):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"render file not found: {render.file_path}")
    return FileResponse(
        path=render.file_path,
        media_type="application/octet-stream",
        filename=render.filename,
    )


# ─── Render progress + cancellation (Task 06) ────────────────────────────


class RenderProgressResponse(BaseModel):
    render_id: int
    status: str  # pending, rendering, complete, cancelled, failed
    progress_percent: float = 0.0
    file_path: Optional[str] = None
    file_size: Optional[int] = None


@router.get("/{render_id}/progress", response_model=RenderProgressResponse)
def render_progress(
    project_id: str,
    render_id: int,
    user: CurrentUser = Depends(require_viewer),
    db: Session = Depends(get_db),
):
    """Return persisted render lifecycle progress."""
    render = db.get(Render, render_id)
    if render is None or render.project_id != project_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "render not found")
    status_map = {
        RenderStatus.PENDING: "pending",
        RenderStatus.QUEUED: "pending",
        RenderStatus.ADDING_JOB: "rendering",
        RenderStatus.QUEUED_IN_RESOLVE: "rendering",
        RenderStatus.RENDERING: "rendering",
        RenderStatus.VERIFYING: "rendering",
        RenderStatus.COMPLETED: "complete",
        RenderStatus.FAILED: "failed",
        RenderStatus.CANCEL_REQUESTED: "cancelling",
        RenderStatus.CANCELLED: "cancelled",
        RenderStatus.TIMED_OUT: "failed",
        RenderStatus.NEEDS_REVIEW: "failed",
    }
    return RenderProgressResponse(
        render_id=render_id,
        status=status_map.get(render.status, render.status.value.lower()),
        progress_percent=100.0 if render.status == RenderStatus.COMPLETED else (render.progress_percent or 0.0),
        file_path=render.file_path,
        file_size=render.size,
    )


class CancelRenderResponse(BaseModel):
    render_id: int
    cancelled: bool
    status: str = "CANCELLED"
    message: str


@router.post("/{render_id}/cancel", response_model=CancelRenderResponse)
def cancel_render(
    project_id: str,
    render_id: int,
    user: CurrentUser = Depends(require_editor),
    db: Session = Depends(get_db),
):
    """Request and, where possible, confirm render cancellation."""
    render = db.get(Render, render_id)
    if render is None or render.project_id != project_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "render not found")
    if render.status == RenderStatus.COMPLETED:
        raise HTTPException(status.HTTP_409_CONFLICT, "completed render cannot be cancelled")
    updated = cancel_render_lifecycle(db, render)
    cancelled = updated.status == RenderStatus.CANCELLED
    return CancelRenderResponse(
        render_id=render_id,
        cancelled=cancelled,
        status=updated.status.value,
        message=(
            "Render cancelled. Re-dispatch to create a new version."
            if cancelled
            else f"Render cancellation is {updated.status.value}; acknowledgement/reconciliation is still required."
        ),
    )
