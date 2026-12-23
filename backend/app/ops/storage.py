"""Where the disk space goes, and what could be cleaned (Phase 12). It only reads: nothing is ever deleted here.

For each project: its size by top-level folder, its largest files, and the files that could be cleaned, each with the
reason. For each disk: the free space. Cleaning stays a person's decision.
"""
from __future__ import annotations

import os
import shutil
from typing import Any, Dict, List, Optional

from sqlalchemy import create_engine, inspect, text

PROXY_FOLDER = "08_Proxy_Media"
NOT_DELIVERED = ("FAILED", "CANCELLED", "TIMED_OUT")


def _walk(root: str) -> List[Dict[str, Any]]:
    files = []
    for folder, _dirs, names in os.walk(root):
        for name in names:
            path = os.path.join(folder, name)
            try:
                files.append({"path": path, "size": os.path.getsize(path)})
            except OSError:
                continue
    return files


def _top(root: str, path: str) -> str:
    rel = os.path.relpath(path, root)
    first = rel.split(os.sep, 1)[0]
    return first if os.sep in rel else "(project folder)"


def _project(connection, project_id: str, name: str, kind: str, status: str, root: str, largest: int) -> Dict[str, Any]:
    files = _walk(root)
    folders: Dict[str, int] = {}
    for f in files:
        folders[_top(root, f["path"])] = folders.get(_top(root, f["path"]), 0) + f["size"]
    cleanable: List[Dict[str, Any]] = []
    proxies = folders.get(PROXY_FOLDER, 0)
    if status == "COMPLETED" and proxies and kind != "photo":  # photo previews are shown on the Photos page
        cleanable.append({"what": os.path.join(root, PROXY_FOLDER), "bytes": proxies,
                          "why": "proxies of a finished project; they can be made again from the originals"})
    if "renders" in inspect(connection).get_table_names():
        rows = connection.execute(text("SELECT file_path, status FROM renders WHERE project_id = :p"),
                                  {"p": project_id}).all()
        for path, render_status in rows:
            if str(render_status) in NOT_DELIVERED and os.path.isfile(path):
                cleanable.append({"what": path, "bytes": os.path.getsize(path),
                                  "why": f"a render that ended {render_status}; never delivered"})
    return {
        "project": name,
        "status": status,
        "root": root,
        "bytes": sum(folders.values()),
        "files": len(files),
        "by_folder": dict(sorted(folders.items(), key=lambda kv: -kv[1])),
        "largest_files": sorted(files, key=lambda f: -f["size"])[:largest],
        "could_be_cleaned": cleanable,
        "could_be_cleaned_bytes": sum(c["bytes"] for c in cleanable),
    }


def storage_report(database_url: str, *, largest: int = 5) -> Dict[str, Any]:
    engine = create_engine(database_url)
    projects, missing = [], []
    try:
        with engine.connect() as connection:
            rows = connection.execute(text("SELECT id, name, type, status, root_path FROM projects "
                                           "WHERE root_path IS NOT NULL ORDER BY name")).all()
            for project_id, name, kind, status, root in rows:
                if not os.path.isdir(root):
                    missing.append({"project": name, "root": root})
                    continue
                projects.append(_project(connection, project_id, name, str(kind), str(status), root, largest))
    finally:
        engine.dispose()
    disks: Dict[str, Dict[str, Any]] = {}
    for p in projects:
        drive = os.path.splitdrive(p["root"])[0] or os.path.abspath(os.sep)
        if drive not in disks:
            usage = shutil.disk_usage(p["root"])
            disks[drive] = {"total": usage.total, "free": usage.free, "free_percent": round(100 * usage.free / usage.total, 1)}
    projects.sort(key=lambda p: -p["bytes"])
    return {
        "projects": projects,
        "project_folders_missing": missing,
        "disks": disks,
        "total_bytes": sum(p["bytes"] for p in projects),
        "could_be_cleaned_bytes": sum(p["could_be_cleaned_bytes"] for p in projects),
        "note": "Nothing was deleted. Cleaning is your decision.",
    }


def human(size: Optional[float]) -> str:
    size = float(size or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"
