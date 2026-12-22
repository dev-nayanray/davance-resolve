"""Operating modes: who starts a task and who decides at a creative gate.

    AUTO    agents run by themselves; creative gates approve themselves when
            the result has nothing for the owner to look at.
    HYBRID  agents run by themselves; the owner decides at every gate.
            This is the default and how the system worked before modes existed.
    MANUAL  nothing runs until the owner starts it; the owner decides at every gate.
    CUSTOM  a project setting only: each agent follows its own mode, and
            agents without one follow HYBRID.

The most specific setting wins: task, then (in a CUSTOM project) agent, then
project.

Rights, final render, package, publishing and the final photo approval are never approved automatically,
in any mode. `OWNER_ONLY_GATES` is the single place that rule lives.
"""
from __future__ import annotations

from enum import Enum
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from app.db.models import AgentSetting, Project, Task
from app.workflow.stages import WorkflowStage


class OperatingMode(str, Enum):
    AUTO = "AUTO"
    MANUAL = "MANUAL"
    HYBRID = "HYBRID"
    CUSTOM = "CUSTOM"


DEFAULT_MODE = OperatingMode.HYBRID

CREATIVE_GATES = frozenset(
    {
        WorkflowStage.EDITING_PLAN_APPROVAL,
        WorkflowStage.COLOR_APPROVAL,
        WorkflowStage.AUDIO_APPROVAL,
        WorkflowStage.PHOTO_PLAN_APPROVAL,
        WorkflowStage.PHOTO_EDIT_APPROVAL,
    }
)
OWNER_ONLY_GATES = frozenset(
    {
        WorkflowStage.FINAL_RIGHTS_REVIEW,
        WorkflowStage.FINAL_RENDER_APPROVAL,
        WorkflowStage.PACKAGE_APPROVAL,
        WorkflowStage.PUBLISH_APPROVAL,
        WorkflowStage.PHOTO_FINAL_APPROVAL,
    }
)


def _parse(value: Optional[str]) -> Optional[OperatingMode]:
    try:
        return OperatingMode(value) if value else None
    except ValueError:
        return None


def agent_setting(db: Session, catalog_id: Optional[str]) -> Optional[AgentSetting]:
    return db.get(AgentSetting, catalog_id) if catalog_id else None


def effective_mode(db: Session, project: Project, task: Task, catalog_id: Optional[str]) -> OperatingMode:
    """The mode that applies to `task`. Never returns CUSTOM."""
    own = _parse(task.mode_override)
    if own and own != OperatingMode.CUSTOM:
        return own
    project_mode = _parse(project.operating_mode) or DEFAULT_MODE
    if project_mode != OperatingMode.CUSTOM:
        return project_mode
    setting = agent_setting(db, catalog_id)
    agent_mode = _parse(setting.mode) if setting else None
    return agent_mode if agent_mode and agent_mode != OperatingMode.CUSTOM else DEFAULT_MODE


def needs_owner_look(output_json: Dict[str, Any]) -> Optional[str]:
    """Why a creative result may not approve itself in AUTO mode, or None."""
    audio_qc = output_json.get("audio_qc")
    status = audio_qc.get("status") if isinstance(audio_qc, dict) else None
    if status in {"NO_AUDIO", "FAIL"}:
        return f"audio result is {status}"
    warnings = [w for w in output_json.get("warnings") or [] if w]
    return f"the agent reported: {warnings[0]}" if warnings else None
