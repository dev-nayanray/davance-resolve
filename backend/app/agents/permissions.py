"""What an agent may do, enforced around every task the worker runs.

  - It may only run the stages the catalogue gives it, and only while enabled.
  - Files it reports must be inside the project folders it may write to.
  - Original media must be the same after the task as before it.
  - It may not spend past the cost limits in its active configuration.
"""
from __future__ import annotations

import os
from typing import Any, Dict, Iterator, List, Tuple

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.agents.catalog import COMPONENT_BY_STAGE, Component
from app.db.models import AgentConfig, AgentOutput, AgentSetting, ProjectAsset, Task
from app.workflow.stages import WorkflowStage

ORIGINAL_FOLDERS = ("02_Raw_Footage", "03_Audio", "04_Images", "05_Stock_Media")

# Output fields that name a file the agent created.
_CREATED_FILE_KEYS = {"processed_path", "manual_delivery_path", "otio_path", "delivery_report_path", "delivery_zip_path", "proxy_path",
                     "preview", "fusion_comp", "report"}


class PermissionDenied(RuntimeError):
    """The agent is not allowed to do this. Never retried automatically."""


def component_for_task(task: Task) -> Component:
    component = COMPONENT_BY_STAGE.get(WorkflowStage(task.stage))
    if component is None:
        raise PermissionDenied(f"no agent is responsible for stage {task.stage_name}")
    return component


def is_enabled(db: Session, component: Component) -> bool:
    # Shared components (QC, rights, approvals) are safety systems: they have no off switch.
    if component.is_shared:
        return True
    setting = db.get(AgentSetting, component.id)
    return setting is None or setting.enabled


def check_before(db: Session, task: Task) -> Component:
    """Raise PermissionDenied unless the responsible agent may run this task now."""
    component = component_for_task(task)
    if not is_enabled(db, component):
        raise PermissionDenied(f"{component.name} is switched off by the owner")
    config = (
        db.query(AgentConfig)
        .filter(AgentConfig.agent_id == task.agent_id, AgentConfig.is_active.is_(True))
        .order_by(AgentConfig.id.desc())
        .first()
    )
    limit = config.cost_cap_per_project_usd if config else None
    if limit is not None:
        spent = (
            db.query(func.coalesce(func.sum(AgentOutput.cost_usd), 0.0))
            .filter(AgentOutput.project_id == task.project_id, AgentOutput.agent_id == task.agent_id)
            .scalar()
        )
        if spent >= limit:
            raise PermissionDenied(f"{component.name} has reached its cost limit for this project (${limit:.2f})")
    return component


def _created_files(value: Any) -> Iterator[str]:
    if isinstance(value, dict):
        for key, item in value.items():
            if key in _CREATED_FILE_KEYS and isinstance(item, str) and item:
                yield item
            elif key == "design_previews" and isinstance(item, list):
                yield from (p for p in item if isinstance(p, str) and p)
            elif key == "thumbnails" and isinstance(item, list):
                yield from (t["file_path"] for t in item if isinstance(t, dict) and t.get("file_path"))
            else:
                yield from _created_files(item)
    elif isinstance(value, list):
        for item in value:
            yield from _created_files(item)


def _is_within(path: str, folder: str) -> bool:
    path, folder = (os.path.normcase(os.path.realpath(p)) for p in (path, folder))
    return path == folder or path.startswith(folder + os.sep)


def check_created_files(component: Component, output: Dict[str, Any], project_root: str | None) -> None:
    """Raise PermissionDenied when the output names a file outside the agent's folders."""
    if not project_root:
        return
    allowed = [os.path.join(project_root, folder) for folder in component.writes]
    for path in _created_files(output):
        if not any(_is_within(path, folder) for folder in allowed):
            raise PermissionDenied(f"{component.name} may not write to {path}")


def originals_fingerprint(db: Session, project_id: str) -> List[Tuple[str, int, int]]:
    """Size and modification time of every registered original file."""
    rows = (
        db.query(ProjectAsset.file_path)
        .filter(ProjectAsset.project_id == project_id, ProjectAsset.folder.in_(ORIGINAL_FOLDERS), ProjectAsset.is_proxy.is_(False))
        .order_by(ProjectAsset.file_path)
        .all()
    )
    result = []
    for (path,) in rows:
        try:
            info = os.stat(path)
            result.append((path, info.st_size, info.st_mtime_ns))
        except OSError:
            result.append((path, -1, -1))
    return result


def check_originals_unchanged(component: Component, before: List[Tuple[str, int, int]], after: List[Tuple[str, int, int]]) -> None:
    then = {path: rest for path, *rest in before}
    changed = [path for path, *rest in after if path in then and then[path] != rest]
    if changed:
        raise PermissionDenied(f"original media changed while {component.name} was running: {', '.join(changed[:3])}")
