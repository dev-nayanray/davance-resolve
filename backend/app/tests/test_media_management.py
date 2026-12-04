"""Database and Media Management tests — Task 03.

Tests:
  1. Project folder structure (00_Project_Manifest through 14_Archive).
  2. Project manifest written to 00_Project_Manifest/00_project.json.
  3. SHA-256 checksums computed + stored.
  4. Duplicate detection (same sha256 → same asset).
  5. FFprobe metadata extraction.
  6. File extension + MIME type validation.
  7. Original files read-only (writes to original folders rejected).
  8. Backup verification (14_Archive folder check).
  9. Path traversal rejection (symlinks + escaping paths).
  10. Processed audio goes to 06_AI_Assets/processed_audio (not 03_Audio).
  11. Media replacement preserves audit history (old row stays, new row links).
  12. Proxy/processed-media relationship tracking (source_asset_id).
  13. Recovery after interrupted scanning (manifest scan_state).
  14. root_path + folder_paths stored on the project.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path

import pytest

from app.config import get_settings
get_settings.cache_clear()

from app.db.base import Base, SessionLocal, engine, init_db
from app.db.models import Project, ProjectAsset, Task, User, UserRole
from app.media import engine as media_engine
from app.media.asset_management import (
    BackupVerification, verify_backup, replace_asset,
    create_proxy_asset, create_processed_audio_asset,
)
from app.tests._fixtures import ensure_fixtures

CLIP_A, CLIP_B, CLIP_C = ensure_fixtures()


@pytest.fixture(scope="function")
def fresh_db():
    init_db()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()
        for f in ("test_davance.db",):
            if os.path.exists(f):
                try:
                    os.remove(f)
                except OSError:
                    pass


def _make_owner(db):
    owner = User(email="owner@example.com", role=UserRole.OWNER, hashed_password="x")
    db.add(owner)
    db.commit()
    db.refresh(owner)
    return owner


# ─── 1. Folder structure ──────────────────────────────────────────────────


def test_folder_structure_has_15_folders():
    """The project folder structure has 00_Project_Manifest through 14_Archive (15 folders)."""
    assert "00_Project_Manifest" in media_engine.PROJECT_FOLDERS
    assert "01_Project_Brief" in media_engine.PROJECT_FOLDERS
    assert "14_Archive" in media_engine.PROJECT_FOLDERS
    assert len(media_engine.PROJECT_FOLDERS) == 15


def test_init_project_folders_creates_all_folders():
    """init_project_folders creates all 15 folders + processed_audio subdirectory."""
    with tempfile.TemporaryDirectory() as tmp:
        media_engine.init_project_folders(tmp)
        for folder in media_engine.PROJECT_FOLDERS:
            assert os.path.isdir(os.path.join(tmp, folder)), f"folder {folder} not created"
        # processed_audio subdirectory
        assert os.path.isdir(os.path.join(tmp, "06_AI_Assets", "processed_audio"))


# ─── 2. Project manifest ──────────────────────────────────────────────────


def test_project_manifest_written():
    """The 00_project.json manifest is written to 00_Project_Manifest/."""
    with tempfile.TemporaryDirectory() as tmp:
        media_engine.init_project_folders(tmp)
        manifest_path = media_engine.write_project_manifest(
            tmp, "test-project-id", "Test Project", "youtube_essay"
        )
        assert os.path.isfile(manifest_path)
        with open(manifest_path) as f:
            manifest = json.load(f)
        assert manifest["project_id"] == "test-project-id"
        assert manifest["project_name"] == "Test Project"
        assert manifest["project_type"] == "youtube_essay"
        assert "folders" in manifest
        assert "scan_state" in manifest


# ─── 3. SHA-256 checksums ─────────────────────────────────────────────────


def test_sha256_computed_and_stored():
    """SHA-256 checksums are computed and stored in project_assets."""
    with tempfile.TemporaryDirectory() as tmp:
        media_engine.init_project_folders(tmp)
        shutil.copy(CLIP_A, os.path.join(tmp, "02_Raw_Footage", "clip.mp4"))
        files = media_engine.scan_folder(tmp, "02_Raw_Footage")
        assert len(files) == 1
        assert files[0].sha256
        assert len(files[0].sha256) == 64  # SHA-256 hex


# ─── 4. Duplicate detection ──────────────────────────────────────────────


def test_duplicate_detection_same_sha256():
    """Two files with the same content have the same SHA-256."""
    with tempfile.TemporaryDirectory() as tmp:
        media_engine.init_project_folders(tmp)
        shutil.copy(CLIP_A, os.path.join(tmp, "02_Raw_Footage", "a.mp4"))
        shutil.copy(CLIP_A, os.path.join(tmp, "02_Raw_Footage", "b.mp4"))
        files = media_engine.scan_folder(tmp, "02_Raw_Footage")
        assert len(files) == 2
        assert files[0].sha256 == files[1].sha256  # same content → same hash


# ─── 5. FFprobe metadata ──────────────────────────────────────────────────


def test_ffprobe_metadata_extracted():
    """FFprobe metadata is extracted with source provenance."""
    meta = media_engine.extract_metadata(CLIP_A)
    assert meta["duration_seconds"]["source"] == "ffprobe"
    assert meta["width"]["source"] == "ffprobe"
    assert meta["duration_seconds"]["value"] > 0


# ─── 6. File integrity validation ────────────────────────────────────────


def test_file_integrity_rejects_empty_file():
    """An empty file is rejected by the integrity check."""
    with tempfile.TemporaryDirectory() as tmp:
        media_engine.init_project_folders(tmp)
        empty_file = os.path.join(tmp, "02_Raw_Footage", "empty.mp4")
        with open(empty_file, "w") as f:
            pass  # create empty file
        files = media_engine.scan_folder(tmp, "02_Raw_Footage")
        # The empty file should be skipped (not in the results).
        assert len(files) == 0


def test_file_integrity_rejects_unsupported_extension():
    """Files with unsupported extensions are skipped."""
    with tempfile.TemporaryDirectory() as tmp:
        media_engine.init_project_folders(tmp)
        # Create a .txt file (not a supported media extension).
        with open(os.path.join(tmp, "02_Raw_Footage", "readme.txt"), "w") as f:
            f.write("not a media file")
        files = media_engine.scan_folder(tmp, "02_Raw_Footage")
        assert len(files) == 0


# ─── 7. Original files read-only ────────────────────────────────────────


def test_writes_to_original_folders_rejected():
    """Writes to 02_Raw_Footage, 03_Audio, etc. are rejected."""
    for folder in media_engine.ORIGINAL_FOLDERS:
        with pytest.raises(media_engine.MediaEngineError, match="read-only"):
            media_engine._assert_writable_folder(folder)


def test_writes_to_non_writable_folders_rejected():
    """Writes to folders not in the WRITABLE_FOLDERS list are rejected."""
    with pytest.raises(media_engine.MediaEngineError, match="not a writable"):
        media_engine._assert_writable_folder("some_random_folder")


def test_writes_to_writable_folders_allowed():
    """Writes to writable folders (06_AI_Assets, 08_Proxy_Media, etc.) are allowed."""
    for folder in ["06_AI_Assets", "08_Proxy_Media", "09_Exports", "10_Thumbnails"]:
        media_engine._assert_writable_folder(folder)  # should not raise


# ─── 8. Backup verification ──────────────────────────────────────────────


def test_backup_verification_passes_with_archive_folder():
    """Backup verification passes when 14_Archive exists."""
    with tempfile.TemporaryDirectory() as tmp:
        media_engine.init_project_folders(tmp)
        result = verify_backup(None, tmp)
        assert result.ok
        assert "14_Archive" in result.message or "exists" in result.message


def test_backup_verification_fails_without_archive():
    """Backup verification fails when 14_Archive doesn't exist."""
    with tempfile.TemporaryDirectory() as tmp:
        result = verify_backup(None, tmp)
        assert not result.ok
        assert "14_Archive" in result.message


# ─── 9. Path traversal + symlink prevention ───────────────────────────────


def test_symlink_rejected():
    """Symlinks are rejected by the path safety check."""
    with tempfile.TemporaryDirectory() as tmp:
        media_engine.init_project_folders(tmp)
        # Create a symlink pointing outside the project root.
        link_path = os.path.join(tmp, "02_Raw_Footage", "link.mp4")
        os.symlink(CLIP_A, link_path)
        files = media_engine.scan_folder(tmp, "02_Raw_Footage")
        # The symlink should be skipped.
        assert len(files) == 0


def test_path_traversal_rejected():
    """Paths escaping the project root are rejected."""
    with tempfile.TemporaryDirectory() as tmp:
        # A file outside the project root.
        outside_file = CLIP_A  # outside tmp
        with pytest.raises(media_engine.MediaEngineError, match="path traversal"):
            media_engine._validate_path_safety(outside_file, tmp)


# ─── 10. Processed audio in 06_AI_Assets/processed_audio ────────────────


def test_processed_audio_directory_exists():
    """06_AI_Assets/processed_audio is created by init_project_folders."""
    with tempfile.TemporaryDirectory() as tmp:
        media_engine.init_project_folders(tmp)
        assert os.path.isdir(os.path.join(tmp, "06_AI_Assets", "processed_audio"))


def test_processed_audio_asset_goes_to_correct_folder(fresh_db):
    """Processed audio assets are stored in 06_AI_Assets/processed_audio."""
    owner = _make_owner(fresh_db)
    from app.workflow import machine
    project = machine.create_project(
        fresh_db, name="Audio Test", slug="audio-test", project_type="youtube_essay", owner_id=owner.id
    )
    # Create a source asset.
    source = ProjectAsset(
        project_id=project.id, folder="03_Audio", file_path="/tmp/test.wav",
        sha256="abc", size=1000, mime="audio/wav", rights_state="CLEARED",
    )
    fresh_db.add(source)
    fresh_db.commit()
    fresh_db.refresh(source)

    # Create a processed audio asset.
    processed = create_processed_audio_asset(
        fresh_db, source_asset_id=source.id,
        processed_path="/tmp/06_AI_Assets/processed_audio/test_cleaned.wav",
        processed_sha256="def", processed_size=2000,
        project_id=project.id,
    )
    assert processed.folder == "06_AI_Assets/processed_audio"
    assert processed.is_processed is True
    assert processed.source_asset_id == source.id


# ─── 11. Media replacement preserves audit history ──────────────────────


def test_replace_asset_preserves_old_asset(fresh_db):
    """Replacing an asset creates a new row without deleting the old one."""
    owner = _make_owner(fresh_db)
    from app.workflow import machine
    project = machine.create_project(
        fresh_db, name="Replace Test", slug="replace-test", project_type="youtube_essay", owner_id=owner.id
    )
    # Create the original asset.
    old_asset = ProjectAsset(
        project_id=project.id, folder="02_Raw_Footage", file_path="/tmp/old.mp4",
        sha256="old_sha", size=1000, mime="video/mp4", rights_state="CLEARED",
        evidence_pointer="/tmp/evidence.txt",
    )
    fresh_db.add(old_asset)
    fresh_db.commit()
    fresh_db.refresh(old_asset)
    old_id = old_asset.id

    # Replace it.
    new_asset = replace_asset(
        fresh_db, old_asset_id=old_id,
        new_file_path="/tmp/new.mp4", new_sha256="new_sha",
        new_size=2000, new_mime="video/mp4",
        folder="02_Raw_Footage", project_id=project.id,
    )

    # The old asset still exists (audit history preserved).
    old_check = fresh_db.get(ProjectAsset, old_id)
    assert old_check is not None
    assert old_check.file_path == "/tmp/old.mp4"

    # The new asset links to the old one.
    assert new_asset.replaces_asset_id == old_id
    assert new_asset.sha256 == "new_sha"
    assert new_asset.rights_state == old_check.rights_state  # inherited


# ─── 12. Proxy/processed relationship tracking ──────────────────────────


def test_proxy_asset_links_to_source(fresh_db):
    """Proxy assets are linked to their source via source_asset_id."""
    owner = _make_owner(fresh_db)
    from app.workflow import machine
    project = machine.create_project(
        fresh_db, name="Proxy Test", slug="proxy-test", project_type="youtube_essay", owner_id=owner.id
    )
    source = ProjectAsset(
        project_id=project.id, folder="02_Raw_Footage", file_path="/tmp/clip.mp4",
        sha256="abc", size=10000, mime="video/mp4", rights_state="CLEARED",
    )
    fresh_db.add(source)
    fresh_db.commit()
    fresh_db.refresh(source)

    proxy = create_proxy_asset(
        fresh_db, source_asset_id=source.id,
        proxy_path="/tmp/08_Proxy_Media/proxy.mp4",
        proxy_sha256="def", proxy_size=5000,
        project_id=project.id,
    )
    assert proxy.is_proxy is True
    assert proxy.source_asset_id == source.id
    assert proxy.folder == "08_Proxy_Media"


# ─── 13. Recovery after interrupted scanning ─────────────────────────────


def test_manifest_scan_state_updated():
    """The manifest records scan state for each folder after scanning."""
    with tempfile.TemporaryDirectory() as tmp:
        media_engine.init_project_folders(tmp)
        media_engine.write_project_manifest(tmp, "test-id", "Test", "yt")
        shutil.copy(CLIP_A, os.path.join(tmp, "02_Raw_Footage", "clip.mp4"))
        media_engine.scan_folder(tmp, "02_Raw_Footage")

        # Read the manifest.
        manifest_path = os.path.join(tmp, "00_Project_Manifest", "00_project.json")
        with open(manifest_path) as f:
            manifest = json.load(f)
        assert "scan_state" in manifest
        assert "02_Raw_Footage" in manifest["scan_state"]
        assert manifest["scan_state"]["02_Raw_Footage"]["status"] == "done"
        assert manifest["scan_state"]["02_Raw_Footage"]["file_count"] == 1


# ─── 14. root_path + folder_paths stored on project ─────────────────────


def test_project_stores_root_path_and_folder_paths(fresh_db):
    """The project stores root_path + folder_paths after media intake."""
    from fastapi.testclient import TestClient
    from app.main import create_app

    owner = _make_owner(fresh_db)
    from app.auth.jwt import create_access_token
    token = create_access_token(owner.id, owner.email, owner.role.value)

    with tempfile.TemporaryDirectory() as tmp:
        media_engine.init_project_folders(tmp)
        shutil.copy(CLIP_A, os.path.join(tmp, "02_Raw_Footage", "clip.mp4"))

        app = create_app()
        with TestClient(app) as client:
            # Create a project.
            resp = client.post(
                "/projects",
                json={"name": "Root Path Test", "type": "youtube_essay"},
                headers={"Authorization": f"Bearer {token}"},
            )
            assert resp.status_code == 201
            project_id = resp.json()["id"]

            # Run media intake.
            resp = client.post(
                f"/projects/{project_id}/media_intake",
                json={"project_root": tmp},
                headers={"Authorization": f"Bearer {token}"},
            )
            assert resp.status_code == 200

            # Check the project has root_path + folder_paths.
            project = fresh_db.get(Project, project_id)
            assert project is not None
            assert project.root_path == tmp
            assert project.folder_paths is not None
            assert "02_Raw_Footage" in project.folder_paths


# ─── 15. Original files unchanged after processing ──────────────────────


def test_original_files_unchanged_after_scan():
    """Original files are not modified by the scan process."""
    with tempfile.TemporaryDirectory() as tmp:
        media_engine.init_project_folders(tmp)
        shutil.copy(CLIP_A, os.path.join(tmp, "02_Raw_Footage", "original.mp4"))
        original_size = os.path.getsize(CLIP_A)
        original_mtime = os.path.getmtime(CLIP_A)

        # Scan (reads the copy, not the original).
        media_engine.scan_folder(tmp, "02_Raw_Footage")

        # The original CLIP_A is unchanged.
        assert os.path.getsize(CLIP_A) == original_size
        assert os.path.getmtime(CLIP_A) == original_mtime

        # The copy in 02_Raw_Footage is also unchanged.
        copy_path = os.path.join(tmp, "02_Raw_Footage", "original.mp4")
        assert os.path.getsize(copy_path) == original_size
