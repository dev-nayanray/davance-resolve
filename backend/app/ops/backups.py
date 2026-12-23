"""Database backup and restore that can be checked.

A backup is a folder holding the database dump and `manifest.json`: the row count of every
table and the schema version (read from the same snapshot as the dump), the dump's checksum,
and the list of media files with their recorded checksums.

A restore goes only into a database that does not exist yet or has no tables. It never
writes over existing data. After restoring, it compares every table's row count and the
schema version with the manifest and reports any difference.

With `with_media`, the backup also copies every project's folder (and any registered file outside one), each file
with its checksum. A restore with `media_to` puts those files in a new, empty folder, points every stored path at
the new place, and checks every file against its checksum: a full restore on a clean machine.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse, urlunparse

from sqlalchemy import MetaData, Table, create_engine, inspect, select, text, update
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


MEDIA_DIR = "media"


def _roots(connection: Connection) -> List[str]:
    if "projects" not in inspect(connection).get_table_names():
        return []
    rows = connection.execute(text("SELECT root_path FROM projects WHERE root_path IS NOT NULL ORDER BY root_path")).all()
    roots: List[str] = []
    for (root,) in rows:
        root = os.path.normpath(root)
        if os.path.isdir(root) and not any(_inside(root, kept) for kept in roots):
            roots = [kept for kept in roots if not _inside(kept, root)] + [root]
    return sorted(roots)


def _inside(path: str, root: str) -> bool:
    path, root = os.path.normcase(os.path.normpath(path)), os.path.normcase(os.path.normpath(root))
    return path == root or path.startswith(root.rstrip("\\/") + os.sep)


def _copy_tree(source: str, target: Path) -> List[Dict[str, Any]]:
    files = []
    for folder, _dirs, names in os.walk(source):
        for name in sorted(names):
            src = Path(folder) / name
            rel = src.relative_to(source)
            dst = target / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            digest = _sha256(src)
            if _sha256(dst) != digest:
                raise BackupError(f"copy of {src} does not match the original (changed while copying?)")
            files.append({"path": rel.as_posix(), "sha256": digest, "size": dst.stat().st_size})
    return files


def _copy_media(connection: Connection, target: Path) -> Dict[str, Any]:
    """Copy every project folder, and registered files outside them, into target/media. Returns the manifest part."""
    media_root = target / MEDIA_DIR
    copied: List[Dict[str, Any]] = []
    for n, root in enumerate(_roots(connection), start=1):
        folder = f"p{n:03d}"
        copied.append({"original": root, "folder": folder, "files": _copy_tree(root, media_root / folder)})
    outside: List[str] = []
    if "project_assets" in inspect(connection).get_table_names():
        for (file_path,) in connection.execute(text("SELECT DISTINCT file_path FROM project_assets ORDER BY file_path")):
            if any(_inside(file_path, item["original"]) for item in copied):
                continue
            if os.path.isfile(file_path):
                folder = f"f{len(copied) + 1:03d}"
                dst = media_root / folder
                dst.mkdir(parents=True)
                shutil.copy2(file_path, dst / os.path.basename(file_path))
                copied.append({"original": os.path.normpath(file_path), "folder": folder, "single_file": True,
                               "files": [{"path": os.path.basename(file_path), "sha256": _sha256(Path(file_path)),
                                          "size": os.path.getsize(file_path)}]})
            else:
                outside.append(file_path)
    return {"copies": copied, "not_found": outside,
            "files": sum(len(item["files"]) for item in copied),
            "bytes": sum(f["size"] for item in copied for f in item["files"])}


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


def create_backup(database_url: str, out_dir: str | Path, *, verify_media: bool = False,
                  with_media: bool = False) -> Path:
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
                    if with_media:
                        manifest["media_copy"] = _copy_media(connection, target)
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
                    if with_media:
                        manifest["media_copy"] = _copy_media(connection, target)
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


def _path_forms(old: str, new: str) -> List[Tuple[str, str]]:
    """The ways one folder can be written in the database: either slash, and with JSON's doubled backslashes."""
    old_back, new_back = old.replace("/", "\\"), new.replace("/", "\\")
    old_fwd, new_fwd = old.replace("\\", "/"), new.replace("\\", "/")
    forms = {(old_back, new_back), (old_fwd, new_fwd), (old_back.replace("\\", "\\\\"), new_back.replace("\\", "\\\\"))}
    return sorted(forms, key=lambda pair: -len(pair[0]))


class _PathMap:
    """Replace old folders with new ones, whole names only ("…/doc" is not the start of "…/doc 2")."""

    def __init__(self, mapping: List[Tuple[str, str]]):
        self.forms: Dict[str, str] = {}
        for old, new in mapping:
            for old_form, new_form in _path_forms(old, new):
                self.forms[old_form.lower() if os.name == "nt" else old_form] = new_form
        alternatives = "|".join(re.escape(form) for form in sorted(self.forms, key=len, reverse=True))
        flags = re.IGNORECASE if os.name == "nt" else 0
        self.pattern = re.compile(f"(?:{alternatives})(?=$|[\\\\/\"'\\]\\}},;|\\r\\n\\t])", flags) if self.forms else None

    def _new(self, match: "re.Match[str]") -> str:
        found = match.group(0)
        return self.forms[found.lower() if os.name == "nt" else found]

    def text(self, value: str) -> str:
        return self.pattern.sub(self._new, value) if self.pattern else value

    def any(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            return [self.any(item) for item in value]
        if isinstance(value, dict):
            return {self.any(key) if isinstance(key, str) else key: self.any(item) for key, item in value.items()}
        return value

    def count(self, value: Any) -> int:
        if not self.pattern:
            return 0
        if isinstance(value, str):
            return len(self.pattern.findall(value))
        if isinstance(value, list):
            return sum(self.count(item) for item in value)
        if isinstance(value, dict):
            return sum(self.count(key) + self.count(item) for key, item in value.items())
        return 0


def _text_columns(table: Table) -> List[Any]:
    from sqlalchemy import JSON, Enum, String

    return [column for column in table.columns
            if isinstance(column.type, JSON) or (isinstance(column.type, String) and not isinstance(column.type, Enum))]


def _rewrite_paths(target_url: str, paths: _PathMap, *, write: bool) -> Dict[str, Any]:
    """Point every stored path at the new folder (write=True), or count the old paths left (write=False)."""
    engine = create_engine(target_url)
    changed, left, skipped = 0, 0, []
    try:
        metadata = MetaData()
        metadata.reflect(bind=engine)
        with engine.begin() as connection:
            for table in metadata.sorted_tables:
                columns = _text_columns(table)
                keys = list(table.primary_key.columns)
                if not columns:
                    continue
                if not keys:
                    skipped.append(table.name)
                    continue
                for row in connection.execute(select(*keys, *columns)).mappings().all():
                    if not write:
                        left += sum(paths.count(row[c.name]) for c in columns)
                        continue
                    values = {c.name: paths.any(row[c.name]) for c in columns}
                    values = {name: value for name, value in values.items() if value != row[name]}
                    if values:
                        where = [key == row[key.name] for key in keys]
                        connection.execute(update(table).where(*where).values(**values))
                        changed += len(values)
    finally:
        engine.dispose()
    return {"values_changed": changed, "old_paths_left": left, "tables_without_key": skipped}


def _place_media(folder: Path, manifest: Dict[str, Any], media_to: Path) -> Tuple[List[Tuple[str, str]], List[str]]:
    """Copy the backed-up files into media_to; return (old -> new mapping, files that do not match)."""
    mapping, bad = [], []
    used = set()
    for item in manifest["media_copy"]["copies"]:
        source = folder / MEDIA_DIR / item["folder"]
        name = os.path.basename(item["original"].rstrip("\\/")) or item["folder"]
        if item.get("single_file"):
            place = media_to / "_files" / item["folder"]
        else:
            place, n = media_to / name, 2
            while place.name.lower() in used:
                place, n = media_to / f"{name}_{n}", n + 1
            used.add(place.name.lower())
        for entry in item["files"]:
            src, dst = source / entry["path"], place / entry["path"]
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            if _sha256(dst) != entry["sha256"]:
                bad.append(str(dst))
        new = place / item["files"][0]["path"] if item.get("single_file") else place
        mapping.append((item["original"], os.path.normpath(str(new))))
    return mapping, bad


def _check_files(target_url: str) -> Dict[str, Any]:
    """After the move: does every project folder and registered file exist, with its recorded checksum?"""
    engine = create_engine(target_url)
    try:
        with engine.connect() as connection:
            tables = inspect(connection).get_table_names()
            roots = [r for (r,) in connection.execute(text("SELECT root_path FROM projects WHERE root_path IS NOT NULL"))] \
                if "projects" in tables else []
            assets = connection.execute(text("SELECT file_path, sha256 FROM project_assets")).all() \
                if "project_assets" in tables else []
    finally:
        engine.dispose()
    missing = [path for path, _sha in assets if not os.path.isfile(path)]
    mismatched = [path for path, sha in assets if sha and os.path.isfile(path) and _sha256(Path(path)) != sha]
    return {"project_folders": len(roots), "project_folders_missing": [r for r in roots if not os.path.isdir(r)],
            "files_checked": len(assets), "files_missing": missing, "checksum_mismatches": mismatched}


def restore_backup(backup_dir: str | Path, target_url: str, *, media_to: str | Path | None = None) -> Dict[str, Any]:
    """Restore into a new or empty database and compare it with the manifest. Returns a report.

    With `media_to` (a folder that does not exist yet, or is empty), the backed-up files go there too and every
    stored path is pointed at them.
    """
    folder = Path(backup_dir)
    manifest = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    if media_to is not None:
        media_to = Path(media_to)
        if "media_copy" not in manifest:
            raise BackupError("this backup has no files in it (it was made without --with-media)")
        if media_to.exists() and (not media_to.is_dir() or any(media_to.iterdir())):
            raise RestoreRefused(f"{media_to} is not empty; restore files only into a new or empty folder")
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
    report_media: Dict[str, Any] = {}
    media_ok = True
    if media_to is not None:
        media_to.mkdir(parents=True, exist_ok=True)
        mapping, bad = _place_media(folder, manifest, media_to)
        paths = _PathMap(mapping)
        rewritten = _rewrite_paths(target_url, paths, write=True)
        left = _rewrite_paths(target_url, paths, write=False)["old_paths_left"]
        files = _check_files(target_url)
        report_media = {"folder": str(media_to), "copied": manifest["media_copy"]["files"], "copy_mismatches": bad,
                        "moved": [{"from": old, "to": new} for old, new in mapping],
                        "paths_rewritten": rewritten["values_changed"], "old_paths_left": left,
                        "tables_without_key": rewritten["tables_without_key"],
                        "not_in_backup": manifest["media_copy"]["not_found"], **files}
        media_ok = not (bad or left or files["files_missing"] or files["checksum_mismatches"]
                        or files["project_folders_missing"])
    media = manifest.get("media", [])
    present = sum(1 for m in media if os.path.isfile(m["file_path"]))
    if report_media:
        present = report_media["files_checked"] - len(report_media["files_missing"])
    return {
        "ok": not differences and revision == manifest.get("schema_revision") and media_ok,
        "schema_revision": {"backup": manifest.get("schema_revision"), "restored": revision},
        "tables_checked": len(expected),
        "rows_restored": sum(counts.values()),
        "differences": differences,
        "media_files_present": f"{present} of {len(media)}",
        **({"media_restore": report_media} if report_media else {}),
    }
