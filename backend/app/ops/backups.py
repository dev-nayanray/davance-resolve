"""Database backup and restore that can be checked.

A backup is a folder holding the database dump and `manifest.json`: the row count of every
table and the schema version (read from the same snapshot as the dump), the dump's checksum,
and the list of media files with their recorded checksums.

A restore goes only into a database that does not exist yet or has no tables. It never
writes over existing data. After restoring, it compares every table's row count and the
schema version with the manifest and reports any difference.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse, urlunparse

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Connection

FORMAT_VERSION = 1
MANIFEST = "manifest.json"


class BackupError(RuntimeError):
    pass


class RestoreRefused(BackupError):
    """The target database already holds data."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _is_sqlite(url: str) -> bool:
    return url.startswith("sqlite")


def _sqlite_path(url: str) -> Path:
    return Path(url.split(":///", 1)[1])


def _libpq(url: str) -> Tuple[str, Dict[str, str]]:
    """A URL pg_dump understands, with the password moved into the environment (not the process list)."""
    parsed = urlparse(url.replace("postgresql+psycopg://", "postgresql://", 1).replace("postgresql+psycopg2://", "postgresql://", 1))
    env = dict(os.environ)
    if parsed.password:
        env["PGPASSWORD"] = parsed.password
    netloc = parsed.hostname or ""
    if parsed.username:
        netloc = f"{parsed.username}@{netloc}"
    if parsed.port:
        netloc = f"{netloc}:{parsed.port}"
    return urlunparse(parsed._replace(netloc=netloc)), env


def _run(command: List[str], env: Optional[Dict[str, str]] = None) -> None:
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=3600, env=env)
    except FileNotFoundError as exc:
        raise BackupError(f"{command[0]} is not installed or not on PATH") from exc
    if done.returncode != 0:
        raise BackupError(f"{command[0]} failed: {done.stderr.strip()[:500]}")


def _counts(connection: Connection) -> Dict[str, int]:
    tables = sorted(inspect(connection).get_table_names())
    return {name: connection.execute(text(f'SELECT COUNT(*) FROM "{name}"')).scalar_one() for name in tables}


def _revision(connection: Connection) -> Optional[str]:
    if "alembic_version" not in inspect(connection).get_table_names():
        return None
    return connection.execute(text("SELECT version_num FROM alembic_version")).scalar()


def _media(connection: Connection, verify: bool) -> List[Dict[str, Any]]:
    if "project_assets" not in inspect(connection).get_table_names():
        return []
    rows = connection.execute(
        text("SELECT project_id, file_path, sha256, size FROM project_assets ORDER BY project_id, file_path")
    ).all()
    media = []
    for project_id, file_path, sha256, size in rows:
        exists = os.path.isfile(file_path)
        item = {"project_id": project_id, "file_path": file_path, "sha256": sha256, "size": size, "exists": exists}
        if verify and exists and sha256:
            item["checksum_matches"] = _sha256(Path(file_path)) == sha256
        media.append(item)
    return media


def _new_folder(out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    for n in range(100):
        target = out_dir / (f"davance-{stamp}" + (f"-{n}" if n else ""))
        try:
            target.mkdir()
            return target
        except FileExistsError:
            continue
    raise BackupError("could not create a new backup folder")


def create_backup(database_url: str, out_dir: str | Path, *, verify_media: bool = False) -> Path:
    """Write a new backup folder under `out_dir` and return it. Never reuses an existing folder."""
    target = _new_folder(Path(out_dir))
    manifest: Dict[str, Any] = {
        "format_version": FORMAT_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "database": "sqlite" if _is_sqlite(database_url) else "postgresql",
    }
    try:
        if _is_sqlite(database_url):
            dump = target / "database.sqlite3"
            source = sqlite3.connect(_sqlite_path(database_url))
            copy = sqlite3.connect(dump)
            with copy:
                source.backup(copy)
            source.close()
            copy.close()
            engine = create_engine(f"sqlite:///{dump.as_posix()}")
            try:
                with engine.connect() as connection:  # counted from the copy itself
                    manifest.update(tables=_counts(connection), schema_revision=_revision(connection),
                                    media=_media(connection, verify_media))
            finally:
                engine.dispose()
        else:
            dump = target / "database.dump"
            libpq_url, env = _libpq(database_url)
            engine = create_engine(database_url)
            try:
                with engine.connect() as connection:
                    # Count inside one snapshot and let pg_dump read the same snapshot,
                    # so the numbers describe exactly what is in the dump.
                    connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
                    snapshot = connection.execute(text("SELECT pg_export_snapshot()")).scalar_one()
                    manifest.update(tables=_counts(connection), schema_revision=_revision(connection),
                                    media=_media(connection, verify_media))
                    _run(["pg_dump", "--format=custom", f"--snapshot={snapshot}", "--file", str(dump), libpq_url], env)
                    connection.rollback()
            finally:
                engine.dispose()
        manifest["dump"] = {"file": dump.name, "sha256": _sha256(dump), "size": dump.stat().st_size}
        media = manifest.get("media", [])
        manifest["media_summary"] = {
            "files": len(media),
            "missing": sum(1 for m in media if not m["exists"]),
            "checksum_mismatches": sum(1 for m in media if m.get("checksum_matches") is False),
            "verified": verify_media,
        }
        (target / MANIFEST).write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")
    except Exception:
        shutil.rmtree(target, ignore_errors=True)  # only the folder this call created
        raise
    return target


def _pg_admin(url: str) -> Tuple[str, str]:
    """(maintenance URL, database name) for creating the target database."""
    parsed = urlparse(url)
    return urlunparse(parsed._replace(path="/postgres")), parsed.path.lstrip("/")


def restore_backup(backup_dir: str | Path, target_url: str) -> Dict[str, Any]:
    """Restore into a new or empty database and compare it with the manifest. Returns a report."""
    folder = Path(backup_dir)
    manifest = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    dump = folder / manifest["dump"]["file"]
    if _sha256(dump) != manifest["dump"]["sha256"]:
        raise BackupError("the dump file does not match its checksum in the manifest; it is damaged or was changed")
    if manifest["database"] == "sqlite" and not _is_sqlite(target_url):
        raise BackupError("a SQLite backup can only be restored to a SQLite file")
    if manifest["database"] == "postgresql" and _is_sqlite(target_url):
        raise BackupError("a PostgreSQL backup can only be restored to PostgreSQL")

    if _is_sqlite(target_url):
        path = _sqlite_path(target_url)
        if path.exists():
            raise RestoreRefused(f"{path} already exists; restore only into a new file")
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(dump, path)
    else:
        admin_url, name = _pg_admin(target_url)
        admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
        try:
            with admin.connect() as connection:
                exists = connection.execute(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name}).scalar()
                if not exists:
                    connection.execute(text(f'CREATE DATABASE "{name}"'))
        finally:
            admin.dispose()
        engine = create_engine(target_url)
        try:
            with engine.connect() as connection:
                if inspect(connection).get_table_names():
                    raise RestoreRefused(f"database {name!r} already has tables; restore only into a new or empty database")
        finally:
            engine.dispose()
        libpq_url, env = _libpq(target_url)
        _run(["pg_restore", "--no-owner", "--exit-on-error", "--dbname", libpq_url, str(dump)], env)

    engine = create_engine(target_url)
    try:
        with engine.connect() as connection:
            counts, revision = _counts(connection), _revision(connection)
    finally:
        engine.dispose()
    expected = manifest["tables"]
    differences = {
        table: {"backup": expected.get(table), "restored": counts.get(table)}
        for table in sorted(expected.keys() | counts.keys())
        if expected.get(table) != counts.get(table)
    }
    media = manifest.get("media", [])
    present = sum(1 for m in media if os.path.isfile(m["file_path"]))
    return {
        "ok": not differences and revision == manifest.get("schema_revision"),
        "schema_revision": {"backup": manifest.get("schema_revision"), "restored": revision},
        "tables_checked": len(expected),
        "rows_restored": sum(counts.values()),
        "differences": differences,
        "media_files_present": f"{present} of {len(media)}",
    }
