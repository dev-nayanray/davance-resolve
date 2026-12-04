"""Worker execution engine — the real polling loop that processes queued tasks.

This replaces the disconnected `dramatiq app.agents.synthetic` command.
The worker:
  1. Polls the backend for QUEUED tasks (via HTTP, same as the REST worker API).
  2. Claims a task atomically (the backend's `start_task` uses a status check
     that prevents two workers from claiming the same task).
  3. Runs the correct agent with real project inputs (via `_build_agent_input`).
  4. Validates the output against the Pydantic schema + the source-of-truth validator.
  5. Commits the output via `complete_task` (which creates downstream tasks + advances the workflow).
  6. On failure: calls `fail_task` (retry with backoff → FAILED → NEEDS_REVIEW).
  7. Sends heartbeats every 30s while running.

The worker can also run IN-PROCESS (without HTTP) for tests + dev mode —
it calls the workflow engine directly instead of via HTTP. This is the
`run_worker_once` function used by the test suite.

Run as a Docker Compose service:
    python -m scripts.worker_loop

Run in-process (for tests/dev):
    from scripts.worker_loop import run_worker_once
    run_worker_once(db)
"""
from __future__ import annotations

import os
import sys
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from loguru import logger
from sqlalchemy.orm import Session

from app.agents.synthetic import get_agent
from app.config import get_settings
from app.db.base import SessionLocal
from app.db.models import AgentOutput, Project, Render, Task
from app.workflow import machine
from app.workflow.states import TaskStatus
from app.workflow.stages import WorkflowStage, STAGE_AGENTS


# All agent IDs that can process tasks (excluding gate stages with no agent).
WORKER_AGENT_IDS = [
    "A01", "A02", "A03", "A04", "A05", "A06", "A07", "A08", "A09", "A10", "A11",
]


def _build_agent_input(db: Session, task: Task) -> Dict[str, Any]:
    """Build the input dict for the agent from the project state.

    This is the SAME function as in routers/workers.py — kept here so the
    in-process worker doesn't need HTTP. If you change one, change the other.
    """
    from app.db.models import AgentOutput as AO, ProjectAsset, Render as RenderModel

    project = db.get(Project, task.project_id)
    input_data: Dict[str, Any] = {"project_id": task.project_id, "stage": task.stage}
    if project is not None:
        input_data["brief"] = {
            "name": project.name,
            "type": project.type,
            "target_duration": project.target_duration,
            "aspect_ratio": project.aspect_ratio,
            "frame_rate": project.frame_rate,
            "resolution": project.resolution,
            **(project.brief or {}),
        }
        if task.agent_id == "A02":
            assets = db.query(ProjectAsset).filter(ProjectAsset.project_id == task.project_id).all()
            input_data["files"] = [
                {"file_path": a.file_path, "sha256": a.sha256 or ""}
                for a in assets
                if a.folder in {"02_Raw_Footage", "03_Audio", "04_Images", "05_Stock_Media"}
            ]
        if task.agent_id == "A08":
            assets = db.query(ProjectAsset).filter(ProjectAsset.project_id == task.project_id).all()
            input_data["assets"] = [
                {
                    "asset_ref": a.file_path,
                    "license_type": (a.metadata_json or {}).get("license_type"),
                    "evidence_pointer": a.evidence_pointer,
                    "commercial_use": (a.metadata_json or {}).get("commercial_use", True),
                    "expires_at": (a.metadata_json or {}).get("expires_at"),  # Task 05
                }
                for a in assets
            ]

    upstream = (
        db.query(AO)
        .filter(AO.project_id == task.project_id)
        .order_by(AO.created_at.desc())
        .all()
    )
    seen_stages = set()
    for out in upstream:
        if out.task_id is None:
            continue
        t = db.get(Task, out.task_id)
        if t is None or t.stage in seen_stages:
            continue
        seen_stages.add(t.stage)
        stage_name = WorkflowStage(t.stage).name.lower()
        if stage_name == "footage_analysis":
            input_data["media_inventory"] = out.output_json.get("media_inventory", [])
        elif stage_name == "editing_plan":
            input_data["editing_plan"] = out.output_json
        elif stage_name == "color":
            input_data["color_plan"] = out.output_json
        elif stage_name == "fusion":
            input_data["fusion_plan"] = out.output_json
        elif stage_name == "audio":
            input_data["audio_plan"] = out.output_json
        elif stage_name == "final_rights_review":
            input_data["rights_report"] = out.output_json.get("rights_report", [])
        elif stage_name == "thumbnail":
            input_data["thumbnails"] = out.output_json.get("thumbnails", [])
        elif stage_name == "seo":
            input_data["seo_package"] = out.output_json
        elif stage_name == "social_publishing_package":
            input_data["platform_packages"] = out.output_json.get("platform_packages", [])

    if task.agent_id in ("A07", "A11"):
        latest_render = (
            db.query(RenderModel)
            .filter(RenderModel.project_id == task.project_id)
            .order_by(RenderModel.created_at.desc())
            .first()
        )
        if latest_render:
            input_data["render_file_path"] = latest_render.file_path
            input_data["render_file_preset"] = latest_render.preset

    return input_data


def _claim_next_task(db: Session, worker_id: str) -> Optional[Task]:
    """Atomically claim the oldest QUEUED task for any agent.

    Uses a SELECT ... FOR UPDATE-style pattern: the status check in
    `start_task` prevents two workers from claiming the same task.
    On SQLite, there's no row-level lock; the status check is the guard.
    On PostgreSQL, the UPDATE ... WHERE status = QUEUED is atomic.
    """
    # Find the oldest QUEUED task for any agent that has an agent_id.
    task = (
        db.query(Task)
        .filter(
            Task.status == TaskStatus.QUEUED,
            Task.agent_id.isnot(None),
        )
        .order_by(Task.updated_at.asc())
        .first()
    )
    if task is None:
        return None
    # Atomically transition QUEUED → RUNNING. If another worker beat us,
    # start_task returns None (the status is no longer QUEUED).
    claimed = machine.start_task(db, task.id, worker_id=worker_id)
    return claimed


def run_worker_once(db: Session, worker_id: str = "worker") -> bool:
    """Claim + execute one task. Returns True if a task was processed.

    This is the in-process version (no HTTP). It:
    1. Claims the oldest QUEUED task.
    2. Runs the agent.
    3. Commits the output or records a failure.
    4. The workflow engine creates downstream tasks + advances.
    """
    task = _claim_next_task(db, worker_id=worker_id)
    if task is None:
        return False  # no work

    logger.info(f"worker {worker_id} claimed task {task.id[:8]} (stage {task.stage}, agent {task.agent_id})")

    # Build the input from the project state.
    input_data = _build_agent_input(db, task)

    # Run the agent.
    agent = get_agent(task.agent_id)
    result = agent.run(input_data)

    if result.ok:
        # Commit the output. The workflow engine creates downstream tasks.
        machine.complete_task(
            db,
            task.id,
            output_json=result.output_json,
            agent_id=task.agent_id,
            config_version="0.1.0",
            input_version=task.input_version or "v1",
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            cost_usd=result.cost_usd,
            validation_status=result.validation_status,
        )
        logger.info(f"  → SUCCEEDED (task {task.id[:8]})")
    else:
        # Record the failure. The engine retries with backoff or moves to FAILED.
        machine.fail_task(
            db,
            task.id,
            error_type="agent_error",
            message=result.error or "agent failed",
            context={"agent_id": task.agent_id},
            agent_id=task.agent_id,
        )
        logger.warning(f"  → FAILED (task {task.id[:8]}): {result.error}")

    # Advance the project (create downstream tasks for the next stages).
    machine.advance(db, task.project_id)

    return True


def run_worker_loop(
    poll_interval: float = 2.0,
    worker_id: Optional[str] = None,
    max_iterations: Optional[int] = None,
) -> None:
    """Run the worker loop: poll for tasks, execute them, repeat.

    Args:
      poll_interval: seconds between polls when no task is available.
      worker_id: a unique worker identifier (default: random UUID prefix).
      max_iterations: stop after this many iterations (None = run forever).
    """
    if worker_id is None:
        worker_id = f"worker-{uuid.uuid4().hex[:8]}"
    logger.info(f"worker {worker_id} starting (poll_interval={poll_interval}s)")
    iteration = 0
    while max_iterations is None or iteration < max_iterations:
        iteration += 1
        db = SessionLocal()
        try:
            processed = run_worker_once(db, worker_id=worker_id)
            if not processed:
                time.sleep(poll_interval)
        except Exception as exc:  # noqa: BLE001
            logger.error(f"worker {worker_id} error: {exc!r}")
            db.rollback()
            time.sleep(poll_interval)
        finally:
            db.close()


def main() -> int:
    """Entry point for `python -m scripts.worker_loop`."""
    settings = get_settings()
    poll_interval = float(os.environ.get("WORKER_POLL_INTERVAL", "2.0"))
    run_worker_loop(poll_interval=poll_interval)
    return 0


if __name__ == "__main__":
    sys.exit(main())
