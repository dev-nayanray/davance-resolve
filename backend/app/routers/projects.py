"""Projects router — create, list, get, advance."""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from loguru import logger
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.auth.rbac import CurrentUser, require_editor, require_owner, require_viewer
from app.db.base import get_db
from app.db.models import Project, Task
from app.workflow import machine
from app.workflow.states import ProjectStatus, TaskStatus

router = APIRouter(prefix="/projects", tags=["projects"])


def _slugify(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "-", name.strip().lower())
    s = re.sub(r"-+", "-", s).strip("-")
    return s or "project"


class CreateProjectRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    slug: Optional[str] = None
    type: str = Field(description="youtube_essay | short | documentary | ...")
    brief: Optional[Dict[str, Any]] = None
    target_platforms: Optional[Dict[str, Any]] = None
    target_duration: Optional[int] = Field(default=None, ge=1, description="seconds")
    aspect_ratio: Optional[str] = None
    frame_rate: Optional[float] = None
    resolution: Optional[str] = None

    @field_validator("aspect_ratio")
    @classmethod
    def _check_ar(cls, v):
        if v is None:
            return v
        if not re.match(r"^\d+:\d+$", v):
            raise ValueError("aspect_ratio must be like '16:9'")
        return v


class ProjectResponse(BaseModel):
    id: str
    name: str
    slug: str
    type: str
    status: str
    owner_id: Optional[int] = None
    target_platforms: Optional[Dict[str, Any]] = None
    target_duration: Optional[int] = None
    aspect_ratio: Optional[str] = None
    frame_rate: Optional[float] = None
    resolution: Optional[str] = None
    brief: Optional[Dict[str, Any]] = None
    created_at: str
    updated_at: str


class TaskSummary(BaseModel):
    id: str
    stage: int
    stage_name: str
    agent_id: Optional[str] = None
    status: str
    retry_count: int
    cost_usd: float
    error: Optional[str] = None
    heartbeat_at: Optional[str] = None


class ProjectDetailResponse(ProjectResponse):
    tasks: List[TaskSummary] = []


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
def create_project(
    req: CreateProjectRequest,
    user: CurrentUser = Depends(require_editor),
    db: Session = Depends(get_db),
):
    """Create a new project. Editor or owner only."""
    slug = req.slug or _slugify(req.name)
    existing = db.query(Project).filter(Project.slug == slug).first()
    if existing is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "slug already in use")
    project = machine.create_project(
        db,
        name=req.name,
        slug=slug,
        project_type=req.type,
        owner_id=user.id,
        brief=req.brief,
        target_platforms=req.target_platforms,
        target_duration=req.target_duration,
        aspect_ratio=req.aspect_ratio,
        frame_rate=req.frame_rate,
        resolution=req.resolution,
    )
    # Auto-advance: move the first task from PENDING to QUEUED.
    machine.advance(db, project.id)
    db.refresh(project)
    return _project_to_response(project)


@router.get("", response_model=List[ProjectResponse])
def list_projects(
    user: CurrentUser = Depends(require_viewer),
    db: Session = Depends(get_db),
    status_filter: Optional[str] = None,
):
    """List projects. Viewer+ can read."""
    q = db.query(Project)
    if status_filter:
        try:
            ps = ProjectStatus(status_filter)
            q = q.filter(Project.status == ps)
        except ValueError:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"unknown status {status_filter}")
    projects = q.order_by(Project.created_at.desc()).all()
    return [_project_to_response(p) for p in projects]


@router.get("/{project_id}", response_model=ProjectDetailResponse)
def get_project(
    project_id: str,
    user: CurrentUser = Depends(require_viewer),
    db: Session = Depends(get_db),
):
    """Get a project with its task graph."""
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "project not found")
    tasks = db.query(Task).filter(Task.project_id == project_id).order_by(Task.stage.asc()).all()
    return ProjectDetailResponse(
        **_project_to_response(project).model_dump(),
        tasks=[
            TaskSummary(
                id=t.id,
                stage=t.stage,
                stage_name=t.stage_name,
                agent_id=t.agent_id,
                status=t.status.value,
                retry_count=t.retry_count,
                cost_usd=t.cost_usd,
                error=t.error,
                heartbeat_at=t.heartbeat_at.isoformat() if t.heartbeat_at else None,
            )
            for t in tasks
        ],
    )


@router.post("/{project_id}/advance", response_model=Dict[str, Any])
def advance_project(
    project_id: str,
    user: CurrentUser = Depends(require_editor),
    db: Session = Depends(get_db),
):
    """Advance the project's workflow. Editor+ can trigger."""
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "project not found")
    result = machine.advance(db, project_id)
    return result


# ─── Phase 3: Media Intake ────────────────────────────────────────────────


class MediaIntakeRequest(BaseModel):
    project_root: str = Field(description="Absolute path to the project root (with 14 folders).")


class MediaIntakeResponse(BaseModel):
    scanned: int
    assets_created: int
    folders_scanned: List[str]


@router.post("/{project_id}/media_intake", response_model=MediaIntakeResponse)
def media_intake(
    project_id: str,
    req: MediaIntakeRequest,
    user: CurrentUser = Depends(require_editor),
    db: Session = Depends(get_db),
):
    """Scan the project's media folders and create `project_assets` rows.

    Walks 02_Raw_Footage, 03_Audio, 04_Images, 05_Stock_Media under
    `project_root`. For each file: compute sha256, size, extension, and
    create a `project_assets` row. The originals are read-only (the Media
    Engine opens them O_RDONLY).

    This populates the asset registry that A02 (Footage Analysis) and A08
    (Rights Intake) read from. The Media Scan workflow stage then advances.
    """
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "project not found")
    if not req.project_root or not req.project_root.strip():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "project_root is required")

    from app.media import engine
    from app.db.models import ProjectAsset

    # Initialize the folder structure if it doesn't exist.
    engine.init_project_folders(req.project_root)

    # Write the project manifest.
    engine.write_project_manifest(req.project_root, project_id, project.name, project.type)

    # Store the root_path + folder_paths on the project.
    project.root_path = req.project_root
    project.folder_paths = {f: os.path.join(req.project_root, f) for f in engine.PROJECT_FOLDERS}

    # Verify backup availability before processing.
    from app.media.asset_management import verify_backup
    backup_check = verify_backup(None, req.project_root)
    if not backup_check.ok:
        logger.warning(f"backup verification failed: {backup_check.message}")

    folders = ["02_Raw_Footage", "03_Audio", "04_Images", "05_Stock_Media"]
    total_assets = 0
    scanned_count = 0
    scanned_folders: List[str] = []
    for folder in folders:
        files = engine.scan_folder(req.project_root, folder)
        if files:
            scanned_folders.append(folder)
        for f in files:
            scanned_count += 1
            # Idempotent: skip if an asset row for this path already exists.
            existing = (
                db.query(ProjectAsset)
                .filter(ProjectAsset.project_id == project_id, ProjectAsset.file_path == f.file_path)
                .first()
            )
            if existing is not None:
                # Update sha256/size in case the file changed (rare).
                existing.sha256 = f.sha256
                existing.size = f.size
                continue
            db.add(
                ProjectAsset(
                    project_id=project_id,
                    folder=folder,
                    file_path=f.file_path,
                    sha256=f.sha256,
                    size=f.size,
                    mime=f.extension,  # extension as a placeholder; A02 fills ffprobe mime
                    rights_state="PENDING",  # A08 will resolve this
                    metadata_json={},
                )
            )
            total_assets += 1
    db.commit()
    return MediaIntakeResponse(scanned=scanned_count, assets_created=total_assets, folders_scanned=scanned_folders)


class AssetResponse(BaseModel):
    id: int
    folder: str
    file_path: str
    sha256: Optional[str] = None
    size: Optional[int] = None
    rights_state: str
    evidence_pointer: Optional[str] = None
    attribution: Optional[str] = None


@router.get("/{project_id}/assets", response_model=List[AssetResponse])
def list_assets(
    project_id: str,
    user: CurrentUser = Depends(require_viewer),
    db: Session = Depends(get_db),
):
    """List a project's assets (media + rights states)."""
    from app.db.models import ProjectAsset

    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "project not found")
    rows = db.query(ProjectAsset).filter(ProjectAsset.project_id == project_id).order_by(ProjectAsset.folder, ProjectAsset.file_path).all()
    return [
        AssetResponse(
            id=r.id,
            folder=r.folder,
            file_path=r.file_path,
            sha256=r.sha256,
            size=r.size,
            rights_state=r.rights_state.value,
            evidence_pointer=r.evidence_pointer,
            attribution=r.attribution,
        )
        for r in rows
    ]


class UpdateAssetRightsRequest(BaseModel):
    license_type: Optional[str] = None
    evidence_pointer: Optional[str] = None
    commercial_use: bool = True
    attribution: Optional[str] = None
    expires_at: Optional[str] = None  # Task 05: license expiry tracking


@router.patch("/{project_id}/assets/{asset_id}", response_model=AssetResponse)
def update_asset_rights(
    project_id: str,
    asset_id: int,
    req: UpdateAssetRightsRequest,
    user: CurrentUser = Depends(require_owner),
    db: Session = Depends(get_db),
):
    """Owner-only: update an asset's license metadata.

    A08 (Rights Intake) reads this metadata to compute the rights_state.
    CLEARED requires a recognized license_type + a non-empty evidence_pointer.
    """
    from app.db.models import ProjectAsset

    asset = db.get(ProjectAsset, asset_id)
    if asset is None or asset.project_id != project_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "asset not found")
    asset.evidence_pointer = req.evidence_pointer or asset.evidence_pointer
    asset.attribution = req.attribution or asset.attribution
    meta = dict(asset.metadata_json or {})
    if req.license_type is not None:
        meta["license_type"] = req.license_type
    meta["commercial_use"] = req.commercial_use
    # Task 05: license expiry tracking
    if req.expires_at is not None:
        meta["expires_at"] = req.expires_at
    asset.metadata_json = meta
    db.commit()
    db.refresh(asset)
    return AssetResponse(
        id=asset.id,
        folder=asset.folder,
        file_path=asset.file_path,
        sha256=asset.sha256,
        size=asset.size,
        rights_state=asset.rights_state.value,
        evidence_pointer=asset.evidence_pointer,
        attribution=asset.attribution,
    )


def _project_to_response(p: Project) -> ProjectResponse:
    return ProjectResponse(
        id=p.id,
        name=p.name,
        slug=p.slug,
        type=p.type,
        status=p.status.value,
        owner_id=p.owner_id,
        target_platforms=p.target_platforms,
        target_duration=p.target_duration,
        aspect_ratio=p.aspect_ratio,
        frame_rate=p.frame_rate,
        resolution=p.resolution,
        brief=p.brief,
        created_at=p.created_at.isoformat(),
        updated_at=p.updated_at.isoformat(),
    )
