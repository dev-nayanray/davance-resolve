"""Library across all projects: media search, duplicate files, and the licence registry.

Read-only. Every row comes from `project_assets`; nothing here changes a file or a licence.
"""
from __future__ import annotations

import os
from collections import defaultdict
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.agents.a08_real import ATTRIBUTION_LICENSES, NON_COMMERCIAL_LICENSES
from app.auth.rbac import CurrentUser, require_viewer
from app.db.base import get_db
from app.db.models import Project, ProjectAsset, RightsState

router = APIRouter(prefix="/library", tags=["library"])

EXPIRY_WARNING_DAYS = 30
KINDS = {
    "video": {".mp4", ".mov", ".mxf", ".mkv", ".avi", ".m4v", ".braw", ".r3d", ".mts"},
    "audio": {".wav", ".mp3", ".aac", ".m4a", ".flac", ".aif", ".aiff"},
    "image": {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp", ".dng", ".cr3", ".nef", ".arw", ".heic"},
}


def kind_of(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    return next((kind for kind, exts in KINDS.items() if ext in exts), "other")


def _file_name(path: str) -> str:
    return path.replace("\\", "/").rsplit("/", 1)[-1]


def _expiry(value: Any) -> Optional[date]:
    """The licence's last valid day, or raises ValueError for text that is not a date."""
    if not value:
        return None
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc)
    return parsed.date()


def licence_warnings(asset: ProjectAsset, today: Optional[date] = None) -> List[Dict[str, str]]:
    """What the owner should look at for one file's licence. An empty list means nothing to do."""
    today = today or datetime.now(timezone.utc).date()
    meta = asset.metadata_json or {}
    licence = meta.get("license_type")
    warnings: List[Dict[str, str]] = []

    def add(code: str, message: str) -> None:
        warnings.append({"code": code, "message": message})

    if asset.rights_state == RightsState.PENDING:
        if licence:
            # recorded by the owner, but the rights step has not checked it yet (for example a MANUAL project)
            add("pending", "licence recorded, not yet checked by the rights step")
        else:
            add("pending", "no licence recorded yet")
    elif asset.rights_state == RightsState.BLOCKED:
        add("blocked", "this file may not be used")
    try:
        expires = _expiry(meta.get("expires_at"))
    except (TypeError, ValueError):
        expires = None
        add("bad_expiry", f"the expiry date {meta.get('expires_at')!r} is not a date (use YYYY-MM-DD)")
    if expires is not None:
        days = (expires - today).days
        if days < 0:
            add("expired", f"the licence expired on {expires.isoformat()}")
        elif days <= EXPIRY_WARNING_DAYS:
            add("expires_soon", f"the licence expires on {expires.isoformat()} (in {days} day{'' if days == 1 else 's'})")
    if meta.get("commercial_use") is False or licence in NON_COMMERCIAL_LICENSES:
        add("non_commercial", "non-commercial use only")
    cleared = asset.rights_state in (RightsState.CLEARED, RightsState.CLEARED_WITH_ATTRIBUTION)
    if cleared and not asset.evidence_pointer:
        add("no_evidence", "cleared, but no evidence of the licence is on file")
    if licence in ATTRIBUTION_LICENSES and not (asset.attribution or "").strip():
        add("no_attribution", f"{licence} requires a credit, and none is written")
    return warnings


class LibraryItem(BaseModel):
    id: int
    project_id: str
    project_name: str
    folder: str
    file_path: str
    file_name: str
    kind: str
    size: Optional[int] = None
    sha256: Optional[str] = None
    rights_state: str
    license_type: Optional[str] = None
    copies: int = 1


class LibraryPage(BaseModel):
    items: List[LibraryItem]
    total: int


@router.get("/assets", response_model=LibraryPage)
def search_assets(
    q: str = "",
    kind: Optional[str] = Query(default=None, pattern="^(video|audio|image|other)$"),
    folder: Optional[str] = None,
    rights: Optional[str] = Query(default=None, pattern="^(CLEARED|CLEARED_WITH_ATTRIBUTION|PENDING|BLOCKED)$"),
    project_id: Optional[str] = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: CurrentUser = Depends(require_viewer),
    db: Session = Depends(get_db),
):
    """Every file in every project, filtered. `copies` counts files with the same content (same checksum)."""
    query = db.query(ProjectAsset, Project.name).join(Project, Project.id == ProjectAsset.project_id)
    if q.strip():
        like = f"%{q.strip().lower()}%"
        query = query.filter(or_(func.lower(ProjectAsset.file_path).like(like), func.lower(Project.name).like(like)))
    if folder:
        query = query.filter(ProjectAsset.folder == folder)
    if rights:
        query = query.filter(ProjectAsset.rights_state == RightsState(rights))
    if project_id:
        query = query.filter(ProjectAsset.project_id == project_id)
    rows = query.order_by(ProjectAsset.created_at.desc(), ProjectAsset.id.desc()).all()
    if kind:
        rows = [(a, name) for a, name in rows if kind_of(a.file_path) == kind]
    page = rows[offset: offset + limit]
    sums = [a.sha256 for a, _ in page if a.sha256]
    copies = dict(
        db.query(ProjectAsset.sha256, func.count(ProjectAsset.id))
        .filter(ProjectAsset.sha256.in_(sums or ["-"])).group_by(ProjectAsset.sha256).all()
    )
    return LibraryPage(
        total=len(rows),
        items=[
            LibraryItem(
                id=a.id, project_id=a.project_id, project_name=name, folder=a.folder, file_path=a.file_path,
                file_name=_file_name(a.file_path), kind=kind_of(a.file_path), size=a.size, sha256=a.sha256,
                rights_state=a.rights_state.value, license_type=(a.metadata_json or {}).get("license_type"),
                copies=copies.get(a.sha256, 1) if a.sha256 else 1,
            )
            for a, name in page
        ],
    )


class DuplicateFile(BaseModel):
    project_id: str
    project_name: str
    file_path: str
    rights_state: str


class DuplicateGroup(BaseModel):
    sha256: str
    size: Optional[int] = None
    files: List[DuplicateFile]


@router.get("/duplicates", response_model=List[DuplicateGroup])
def duplicates(user: CurrentUser = Depends(require_viewer), db: Session = Depends(get_db)):
    """Files with identical content, in one project or several. Proxies and processed copies are left out."""
    repeated = [
        row[0] for row in db.query(ProjectAsset.sha256)
        .filter(ProjectAsset.sha256.isnot(None), ProjectAsset.is_proxy.is_(False), ProjectAsset.is_processed.is_(False))
        .group_by(ProjectAsset.sha256).having(func.count(ProjectAsset.id) > 1).all()
    ]
    groups: Dict[str, List] = defaultdict(list)
    for asset, name in (
        db.query(ProjectAsset, Project.name).join(Project, Project.id == ProjectAsset.project_id)
        .filter(ProjectAsset.sha256.in_(repeated or ["-"]), ProjectAsset.is_proxy.is_(False), ProjectAsset.is_processed.is_(False))
        .order_by(ProjectAsset.created_at.asc())
    ):
        groups[asset.sha256].append((asset, name))
    return [
        DuplicateGroup(
            sha256=sha, size=rows[0][0].size,
            files=[DuplicateFile(project_id=a.project_id, project_name=n, file_path=a.file_path, rights_state=a.rights_state.value)
                   for a, n in rows],
        )
        for sha, rows in sorted(groups.items(), key=lambda kv: -len(kv[1]))
    ]


class LicenceRow(BaseModel):
    asset_id: int
    project_id: str
    project_name: str
    file_name: str
    folder: str
    rights_state: str
    license_type: Optional[str] = None
    evidence_pointer: Optional[str] = None
    attribution: Optional[str] = None
    commercial_use: bool = True
    expires_at: Optional[str] = None
    warnings: List[Dict[str, str]]


@router.get("/licences", response_model=List[LicenceRow])
def licence_registry(
    only_problems: bool = False,
    user: CurrentUser = Depends(require_viewer),
    db: Session = Depends(get_db),
):
    """Every licence in every project, with what needs attention. Problems first, then by project."""
    rows: List[LicenceRow] = []
    for asset, name in (
        db.query(ProjectAsset, Project.name).join(Project, Project.id == ProjectAsset.project_id)
        .filter(ProjectAsset.is_proxy.is_(False), ProjectAsset.is_processed.is_(False))
        .order_by(Project.name.asc(), ProjectAsset.file_path.asc())
    ):
        warnings = licence_warnings(asset)
        if only_problems and not warnings:
            continue
        meta = asset.metadata_json or {}
        rows.append(LicenceRow(
            asset_id=asset.id, project_id=asset.project_id, project_name=name, file_name=_file_name(asset.file_path),
            folder=asset.folder, rights_state=asset.rights_state.value, license_type=meta.get("license_type"),
            evidence_pointer=asset.evidence_pointer, attribution=asset.attribution,
            commercial_use=meta.get("commercial_use", True) is not False,
            expires_at=str(meta["expires_at"]) if meta.get("expires_at") else None, warnings=warnings,
        ))
    rows.sort(key=lambda r: not r.warnings)  # stable: keeps the project order within each half
    return rows


class LutFile(BaseModel):
    name: str
    file: str
    type: Optional[str] = None
    size: Optional[int] = None
    title: Optional[str] = None
    ok: bool
    problem: Optional[str] = None


class RecommendedLut(BaseModel):
    name: str
    type: str
    purpose: str
    built_in: bool
    available: bool
    state: str
    file: Optional[str] = None


class LutLibrary(BaseModel):
    folder: Optional[str] = None
    folder_exists: bool
    files: List[LutFile]
    truncated: bool
    recommended: List[RecommendedLut]


@router.get("/luts", response_model=LutLibrary)
def lut_library(user: CurrentUser = Depends(require_viewer)):
    """The .cube files in the LUT folder (LUT_LIBRARY_DIR), each checked, and which recommended LUTs have a file."""
    from app.config import get_settings
    from app.media.luts import scan_folder

    return LutLibrary(**scan_folder(get_settings().LUT_LIBRARY_DIR))
