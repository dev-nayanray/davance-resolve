"""Backup verification and media replacement utilities — Task 03.

  - verify_backup: checks that a backup of the original media exists before
    processing is allowed to proceed.
  - replace_asset: replaces an asset with a new file WITHOUT destroying the
    old asset's audit history (the old row stays; a new row links to it
    via `replaces_asset_id`).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Dict, Optional

from loguru import logger
from sqlalchemy.orm import Session

from app.db.models import ProjectAsset


@dataclass
class BackupVerification:
    """The result of a backup verification check."""
    ok: bool
    message: str
    backup_path: Optional[str] = None


def verify_backup(file_path: Optional[str], project_root: str) -> BackupVerification:
    """Verify that a backup of the original media exists before processing."""
    archive_path = os.path.join(project_root, "14_Archive")
    if not os.path.isdir(archive_path):
        return BackupVerification(ok=False, message="14_Archive folder does not exist")

    if file_path is not None:
        basename = os.path.basename(file_path)
        backup_copy = os.path.join(archive_path, basename)
        if not os.path.isfile(backup_copy):
            return BackupVerification(ok=False, message=f"no backup copy found for {basename} in 14_Archive")
        return BackupVerification(ok=True, message="backup copy found", backup_path=backup_copy)

    return BackupVerification(ok=True, message="14_Archive folder exists", backup_path=archive_path)


def replace_asset(
    db: Session,
    old_asset_id: int,
    new_file_path: str,
    new_sha256: str,
    new_size: int,
    new_mime: str,
    folder: str,
    project_id: str,
    **extra_metadata: Any,
) -> ProjectAsset:
    """Replace an asset with a new file WITHOUT destroying the old asset.

    The old ProjectAsset row stays (audit history preserved). A new row is
    created with `replaces_asset_id` pointing to the old asset. The old
    asset's `rights_state` is copied to the new asset (the replacement
    inherits the old license, if any).

    Args:
      db: the database session.
      old_asset_id: the ID of the asset being replaced.
      new_file_path: the new file's path.
      new_sha256: the new file's SHA-256.
      new_size: the new file's size in bytes.
      new_mime: the new file's MIME type.
      folder: the folder the new file is in.
      project_id: the project ID.
      extra_metadata: additional metadata to store on the new asset.

    Returns the new ProjectAsset row.
    """
    old_asset = db.get(ProjectAsset, old_asset_id)
    if old_asset is None:
        raise ValueError(f"old asset {old_asset_id} not found")

    # Create the new asset, inheriting the old rights state.
    new_asset = ProjectAsset(
        project_id=project_id,
        folder=folder,
        file_path=new_file_path,
        sha256=new_sha256,
        size=new_size,
        mime=new_mime,
        rights_state=old_asset.rights_state,
        evidence_pointer=old_asset.evidence_pointer,
        attribution=old_asset.attribution,
        replaces_asset_id=old_asset_id,
        metadata_json={
            "replaced_from": old_asset_id,
            "old_sha256": old_asset.sha256,
            "old_file_path": old_asset.file_path,
            **extra_metadata,
        },
    )
    db.add(new_asset)
    db.commit()
    db.refresh(new_asset)
    logger.info(f"replaced asset {old_asset_id} with new asset {new_asset.id} (sha256={new_sha256[:16]}…)")
    return new_asset


def create_proxy_asset(
    db: Session,
    source_asset_id: int,
    proxy_path: str,
    proxy_sha256: str,
    proxy_size: int,
    project_id: str,
) -> ProjectAsset:
    """Create a proxy asset linked to its source via `source_asset_id`.

    The proxy is stored in 08_Proxy_Media and marked `is_proxy=True`.
    """
    old_asset = db.get(ProjectAsset, source_asset_id)
    old_rights = old_asset.rights_state if old_asset else "PENDING"
    proxy_asset = ProjectAsset(
        project_id=project_id,
        folder="08_Proxy_Media",
        file_path=proxy_path,
        sha256=proxy_sha256,
        size=proxy_size,
        mime="video/mp4",
        rights_state=old_rights,
        is_proxy=True,
        source_asset_id=source_asset_id,
        metadata_json={"proxy_of": source_asset_id},
    )
    db.add(proxy_asset)
    db.commit()
    db.refresh(proxy_asset)
    return proxy_asset


def create_processed_audio_asset(
    db: Session,
    source_asset_id: int,
    processed_path: str,
    processed_sha256: str,
    processed_size: int,
    project_id: str,
) -> ProjectAsset:
    """Create a processed-audio asset in 06_AI_Assets/processed_audio.

    Per Task 03: "Never write processed audio into the original 03_Audio
    directory. Use 06_AI_Assets/processed_audio for generated copies."
    """
    old_asset = db.get(ProjectAsset, source_asset_id)
    old_rights = old_asset.rights_state if old_asset else "PENDING"
    asset = ProjectAsset(
        project_id=project_id,
        folder="06_AI_Assets/processed_audio",
        file_path=processed_path,
        sha256=processed_sha256,
        size=processed_size,
        mime="audio/wav",
        rights_state=old_rights,
        is_processed=True,
        source_asset_id=source_asset_id,
        metadata_json={"processed_from": source_asset_id},
    )
    db.add(asset)
    db.commit()
    db.refresh(asset)
    return asset
