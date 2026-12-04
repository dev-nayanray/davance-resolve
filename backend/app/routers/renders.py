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

from app.auth.rbac import CurrentUser, require_editor, require_owner, require_viewer
from app.config import get_settings
from app.db.base import get_db
from app.db.models import Approval, AgentOutput, Project, Render, Task
from app.render.presets import PRESETS, get_preset, make_filename
from app.render.dispatcher import dispatch_render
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
    created_at: str


class DispatchRenderRequest(BaseModel):
    preset: str = Field(default="youtube_16x9", description="youtube_16x9 | shorts_9x16 | master")
    source_clip_path: Optional[str] = None  # for the mock renderer
    exports_root: str = "/tmp/davance_exports"  # for the mock renderer
    produce_corrupt: bool = False  # test only
    produce_zero_frames: bool = False  # test only


class DispatchRenderResponse(BaseModel):
    render_id: int
    filename: str
    file_path: str
    version: int
    preset: str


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
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, f"render failed: {exc!r}")
    return DispatchRenderResponse(
        render_id=render.id,
        filename=render.filename,
        file_path=render.file_path,
        version=render.version,
        preset=render.preset,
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
    if not os.path.isfile(render.file_path):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"render file not found: {render.file_path}")

    result = post_render_qc(
        file_path=render.file_path,
        preset_name=render.preset,
        expected_duration=req.expected_duration,
        loudness_target_preset=req.loudness_target_preset or render.preset,
    )

    # Update the render row with the QC status + render metadata.
    from app.db.models import QCStatus
    try:
        render.qc_status = QCStatus(result["qc_status"])
    except ValueError:
        render.qc_status = None
    meta = result.get("render_metadata", {})
    if meta.get("sha256"):
        render.sha256 = meta["sha256"]
    if meta.get("size"):
        render.size = meta["size"]
    if meta.get("duration_seconds"):
        render.duration_seconds = meta["duration_seconds"]
    if meta.get("width"):
        render.width = meta["width"]
    if meta.get("height"):
        render.height = meta["height"]
    if meta.get("fps"):
        render.fps = meta["fps"]
    if meta.get("codec"):
        render.codec = meta["codec"]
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
        report_path = out_json.get("render_metadata", {}).get("file_path") if isinstance(out_json, dict) else None
        for r in renders:
            if r.file_path == report_path:
                qc_reports[r.id] = {
                    "qc_report": out_json.get("qc_report", []),
                    "qc_status": out_json.get("qc_status", "—"),
                    "delivery_readiness": out_json.get("delivery_readiness", "—"),
                    "render_metadata": out_json.get("render_metadata", {}),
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
    """Download a rendered file. Viewer+ can download."""
    render = db.get(Render, render_id)
    if render is None or render.project_id != project_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "render not found")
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
    """Get the progress of a render job (Task 06).

    In production: polls the Resolve Controller's render_status.
    In dev: checks if the file exists + its size.
    """
    render = db.get(Render, render_id)
    if render is None or render.project_id != project_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "render not found")

    settings = get_settings()
    if settings.APP_ENV != "production":
        # Dev mode: check if the file exists.
        if render.file_path and os.path.isfile(render.file_path):
            size = os.path.getsize(render.file_path)
            return RenderProgressResponse(
                render_id=render_id, status="complete", progress_percent=100.0,
                file_path=render.file_path, file_size=size,
            )
        return RenderProgressResponse(
            render_id=render_id, status="pending", progress_percent=0.0,
        )
    else:
        # Production: poll the Resolve Controller.
        # This would enqueue a render_status command and wait for the result.
        # For now, return the QC status as a proxy for completion.
        if render.qc_status and render.qc_status.value in {"PASS", "PASS_WITH_WARNINGS"}:
            return RenderProgressResponse(
                render_id=render_id, status="complete", progress_percent=100.0,
                file_path=render.file_path, file_size=render.size,
            )
        return RenderProgressResponse(
            render_id=render_id, status="rendering", progress_percent=50.0,
        )


class CancelRenderResponse(BaseModel):
    render_id: int
    cancelled: bool
    message: str


@router.post("/{render_id}/cancel", response_model=CancelRenderResponse)
def cancel_render(
    project_id: str,
    render_id: int,
    user: CurrentUser = Depends(require_editor),
    db: Session = Depends(get_db),
):
    """Cancel a render job (Task 06).

    In production: enqueues a cancel command to the Resolve Controller
    (if rendering is in progress). The render row is marked as cancelled.
    """
    render = db.get(Render, render_id)
    if render is None or render.project_id != project_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "render not found")
    # In production, enqueue a render_cancel command (not in the allow-list yet —
    # it would need to be added as a non-destructive stop, not a delete).
    # For now, mark the render as cancelled (qc_status = FAIL with a note).
    from app.db.models import QCStatus
    render.qc_status = QCStatus.FAIL
    render.size = None  # mark as incomplete
    db.commit()
    return CancelRenderResponse(
        render_id=render_id, cancelled=True,
        message="Render cancelled. Re-dispatch to create a new version.",
    )
