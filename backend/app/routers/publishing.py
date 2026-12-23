"""Publishing router — platform packages, package approval, publish approval,
manual delivery.

Phase 6. The publishing workflow has TWO separate approval gates:
  1. Package Approval (workflow stage 18): owner reviews the 3 thumbnails,
     the SEO package, and the 3 platform packages. APPROVE / REQUEST_CHANGES
     / REJECT.
  2. Publish Approval (workflow stage 19): SEPARATE from package approval.
     Only the owner can publish. APPROVE → the PublisherWorker picks up the
     publish task (if enabled). REJECT → no publish.

Manual delivery: once the owner has approved the package, the manual delivery
zip (prepared by A11) can be downloaded; once the owner has given the publish
approval, the owner can record that it was uploaded by hand. The publications
row is then marked publish_status='manual'. Before those approvals both are
refused (409): nothing leaves the system without the owner's decision.

A11 (the agent) prepares packages; it has NO platform API access. The
PublisherWorker (a separate package in `publisher_worker/`) is the ONLY
component with platform credentials and is gated by Publish Approval.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.auth.service_token import require_service_token, service_token_ok
from fastapi import APIRouter, Depends, Header, HTTPException, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth.rbac import CurrentUser, require_editor, require_owner, require_viewer
from app.db.base import get_db
from app.db.models import AgentOutput, Approval, ApprovalDecision, Project, Publication
from app.publishing.guards import NotApproved, approved_package, approved_publish

router = APIRouter(prefix="/projects/{project_id}/publishing", tags=["publishing"])


class PublicationResponse(BaseModel):
    id: int
    platform: str
    package_path: Optional[str] = None
    publish_status: str
    scheduled_at: Optional[str] = None
    published_at: Optional[str] = None
    platform_video_id: Optional[str] = None
    error: Optional[str] = None
    created_at: str


class PlatformPackagesResponse(BaseModel):
    thumbnails: List[Dict[str, Any]]
    seo_package: Dict[str, Any]
    platform_packages: List[Dict[str, Any]]
    manual_delivery_path: Optional[str] = None


class ManualDeliveryResponse(BaseModel):
    platform: str
    manual_delivery_path: str
    publish_status: str


@router.get("/packages", response_model=PlatformPackagesResponse)
def get_packages(
    project_id: str,
    user: CurrentUser = Depends(require_viewer),
    db: Session = Depends(get_db),
):
    """Get the prepared platform packages (A09 thumbnails + A10 SEO + A11 platforms)."""
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "project not found")

    def _latest(agent_id: str) -> Optional[AgentOutput]:
        return (
            db.query(AgentOutput)
            .filter(AgentOutput.project_id == project_id, AgentOutput.agent_id == agent_id)
            .order_by(AgentOutput.created_at.desc())
            .first()
        )

    a09 = _latest("A09")
    a10 = _latest("A10")
    a11 = _latest("A11")

    return PlatformPackagesResponse(
        thumbnails=a09.output_json.get("thumbnails", []) if a09 else [],
        seo_package=a10.output_json if a10 else {},
        platform_packages=a11.output_json.get("platform_packages", []) if a11 else [],
        manual_delivery_path=a11.output_json.get("manual_delivery_path") if a11 else None,
    )


@router.get("", response_model=List[PublicationResponse])
def list_publications(
    project_id: str,
    user: CurrentUser = Depends(require_viewer),
    db: Session = Depends(get_db),
):
    """List a project's publications (per-platform publish status)."""
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "project not found")
    rows = db.query(Publication).filter(Publication.project_id == project_id).order_by(Publication.created_at).all()
    return [_pub_to_response(p) for p in rows]


class ManualDeliveryRequest(BaseModel):
    platform: str = Field(default="manual", description="manual | youtube | facebook | instagram")


@router.post("/manual_delivery", response_model=ManualDeliveryResponse)
def mark_manual_delivery(
    project_id: str,
    req: ManualDeliveryRequest,
    user: CurrentUser = Depends(require_owner),
    db: Session = Depends(get_db),
):
    """Mark the project as manually delivered (owner-only).

    Creates a Publication row with publish_status='manual' and the manual
    delivery zip path. The owner confirms they have uploaded the package
    manually to the platform.
    """
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "project not found")

    # Only the package the owner approved for publishing may be recorded as delivered.
    try:
        _, approved = approved_publish(db, project_id)
    except NotApproved as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    manual_path = (approved.output_json or {}).get("manual_delivery_path")
    if not manual_path or not os.path.isfile(manual_path):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "manual delivery zip not found (run A11 first)")

    pub = Publication(
        project_id=project_id,
        platform=req.platform,
        package_path=manual_path,
        publish_status="manual",
        published_at=datetime.now(timezone.utc),
    )
    db.add(pub)
    db.commit()
    db.refresh(pub)
    return ManualDeliveryResponse(platform=pub.platform, manual_delivery_path=manual_path, publish_status="manual")


@router.get("/manual_delivery/download")
def download_manual_delivery(
    project_id: str,
    user: CurrentUser = Depends(require_viewer),
    db: Session = Depends(get_db),
):
    """Download the manual delivery zip (viewer+), only after the owner approved this package (409 before)."""
    if db.get(Project, project_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "project not found")
    try:
        _, approved = approved_package(db, project_id)
    except NotApproved as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    manual_path = (approved.output_json or {}).get("manual_delivery_path")
    if not manual_path or not os.path.isfile(manual_path):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "manual delivery zip not found")
    return FileResponse(
        path=manual_path,
        media_type="application/zip",
        filename=os.path.basename(manual_path),
    )


# ─── PublisherWorker poll endpoints (service-token auth) ──────────────────
# The PublisherWorker (a separate Docker Compose service) polls these to get
# publish tasks and post results. Auth via X-Service-Token.
# A `publish` task is created when the owner's Publish Approval is recorded
# (workflow stage 19 → APPROVED) — the workflow engine enqueues a
# `publish` command per platform in the A11 output's `platform_packages`.


def _require_service_token(x_service_token: Optional[str]) -> None:
    if not service_token_ok(x_service_token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid service token")


class PendingPublishTask(BaseModel):
    project_id: str
    publication_id: int
    platform: str
    package: Dict[str, Any]
    video_file_path: str
    thumbnail_path: Optional[str] = None


class PendingPublishResponse(BaseModel):
    tasks: List[PendingPublishTask]


@router.get("/pending", response_model=PendingPublishResponse, dependencies=[Depends(require_service_token)])
def pending_publish(
    x_service_token: Optional[str] = Header(None, alias="X-Service-Token"),
    db: Session = Depends(get_db),
):
    """The PublisherWorker polls this for pending publish tasks.

    Returns publications with publish_status='approved' (i.e. the owner has
    approved the publish but the PublisherWorker hasn't published yet).
    """
    _require_service_token(x_service_token)
    pending = db.query(Publication).filter(Publication.publish_status == "approved").all()
    tasks: List[PendingPublishTask] = []
    for pub in pending:
        # Only a package the owner approved for publishing, as approved; a newer unapproved version is not sent.
        try:
            _, a11 = approved_publish(db, pub.project_id)
        except NotApproved:
            continue
        platform_packages = (a11.output_json or {}).get("platform_packages", [])
        package = next((p for p in platform_packages if p.get("platform") == pub.platform), None)
        if package is None:
            continue
        # Find the rendered file path (the approved render).
        from app.db.models import Render, Approval as ApprovalModel, ApprovalDecision
        from app.render.dispatcher import main_renders

        approved_render = (
            main_renders(db.query(Render).filter(Render.project_id == pub.project_id))
            .order_by(Render.created_at.desc())
            .first()
        )
        video_file_path = approved_render.file_path if approved_render else ""
        thumbnail_path = package.get("thumbnail_ref")
        tasks.append(
            PendingPublishTask(
                project_id=pub.project_id,
                publication_id=pub.id,
                platform=pub.platform,
                package=package,
                video_file_path=video_file_path,
                thumbnail_path=thumbnail_path,
            )
        )
    return PendingPublishResponse(tasks=tasks)


class PublishResultRequest(BaseModel):
    publication_id: int
    ok: bool
    platform_video_id: Optional[str] = None
    error: Optional[str] = None


@router.post("/result", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_service_token)])
def submit_publish_result(
    result: PublishResultRequest,
    x_service_token: Optional[str] = Header(None, alias="X-Service-Token"),
    db: Session = Depends(get_db),
):
    """The PublisherWorker posts the result of a publish attempt here."""
    _require_service_token(x_service_token)
    pub = db.get(Publication, result.publication_id)
    if pub is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "publication not found")
    if result.ok:
        pub.publish_status = "published"
        pub.platform_video_id = result.platform_video_id
        pub.published_at = datetime.now(timezone.utc)
        pub.error = None
    else:
        pub.publish_status = "failed"
        pub.error = result.error
    db.commit()
    return {"ok": True, "publish_status": pub.publish_status.value}


def _pub_to_response(p: Publication) -> PublicationResponse:
    return PublicationResponse(
        id=p.id,
        platform=p.platform,
        package_path=p.package_path,
        publish_status=p.publish_status.value,
        scheduled_at=p.scheduled_at.isoformat() if p.scheduled_at else None,
        published_at=p.published_at.isoformat() if p.published_at else None,
        platform_video_id=p.platform_video_id,
        error=p.error,
        created_at=p.created_at.isoformat(),
    )
