"""Workers router — claim a task, heartbeat, complete/fail.

Workers are authenticated via the controller service token OR an editor's
JWT (for manual re-runs from the dashboard). The worker flow:

    1. GET /workers/claim?agent_id=A02  → claim a QUEUED task for that agent.
    2. POST /workers/{task_id}/heartbeat  → keep the task alive.
    3. POST /workers/{task_id}/complete   → commit the agent output.
    4. POST /workers/{task_id}/fail       → record a failure (retry or FAIL).
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Header, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.agents.synthetic import get_agent
from app.auth.rbac import CurrentUser, get_current_user, require_editor
from app.config import get_settings
from app.db.base import get_db
from app.db.models import AgentOutput, Task
from app.workflow import machine
from app.workflow.states import TaskStatus

router = APIRouter(prefix="/workers", tags=["workers"])


def _service_or_editor_auth(
    x_service_token: Optional[str] = Header(None, alias="X-Service-Token"),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
) -> str:
    """Allow either the controller service token OR an editor JWT.

    Service tokens are for the controller/worker (headless). Editor JWTs
    are for manual re-runs from the dashboard.
    """
    settings = get_settings()
    if x_service_token and x_service_token == settings.CONTROLLER_SERVICE_TOKEN:
        return "service"
    if authorization and authorization.lower().startswith("bearer "):
        # Validate as a JWT; require editor+ role.
        try:
            from app.auth.rbac import require_editor

            # We can't call require_editor directly (it's a dependency); validate manually.
            token = authorization.split(" ", 1)[1]
            from app.auth.jwt import decode_token

            payload = decode_token(token)
            if payload.get("type") != "access":
                raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong token type")
            role = payload.get("role", "")
            if role not in {"owner", "editor"}:
                raise HTTPException(status.HTTP_403_FORBIDDEN, "Editor+ required")
            return payload.get("email", "user")
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid token")
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing service token or bearer token")


class ClaimResponse(BaseModel):
    task_id: str
    project_id: str
    stage: int
    stage_name: str
    agent_id: str
    input_version: Optional[str] = None


@router.get("/claim", response_model=Optional[ClaimResponse])
def claim_task(
    agent_id: str,
    auth: str = Depends(_service_or_editor_auth),
    db: Session = Depends(get_db),
):
    """Claim the oldest QUEUED task for the given agent_id. Returns 404 if none."""
    task = (
        db.query(Task)
        .filter(Task.agent_id == agent_id, Task.status == TaskStatus.QUEUED)
        .order_by(Task.updated_at.asc())
        .first()
    )
    if task is None:
        return None  # FastAPI returns 200 with null body; client treats as "no work"
    claimed = machine.start_task(db, task.id, worker_id=auth)
    if claimed is None:
        # Race: another worker beat us. Return null.
        return None
    return ClaimResponse(
        task_id=claimed.id,
        project_id=claimed.project_id,
        stage=claimed.stage,
        stage_name=claimed.stage_name,
        agent_id=claimed.agent_id,
        input_version=claimed.input_version,
    )


class HeartbeatResponse(BaseModel):
    ok: bool


@router.post("/{task_id}/heartbeat", response_model=HeartbeatResponse)
def heartbeat(
    task_id: str,
    auth: str = Depends(_service_or_editor_auth),
    db: Session = Depends(get_db),
):
    """Update a RUNNING task's heartbeat."""
    ok = machine.heartbeat(db, task_id)
    if not ok:
        raise HTTPException(status.HTTP_409_CONFLICT, "task not RUNNING")
    return HeartbeatResponse(ok=True)


class CompleteRequest(BaseModel):
    agent_id: str
    config_version: str = "0.1.0"
    input_version: str = "default"
    # The output is produced by the synthetic agent in this phase; the worker
    # calls the agent and passes the result here. In Phase 3, the worker will
    # gather real input data (media inventory, etc.) before calling the agent.


class CompleteResponse(BaseModel):
    task_id: str
    status: str
    output_id: int


@router.post("/{task_id}/complete", response_model=CompleteResponse)
def complete_task(
    task_id: str,
    req: CompleteRequest,
    auth: str = Depends(_service_or_editor_auth),
    db: Session = Depends(get_db),
):
    """Run the agent for this task and commit its output.

    Phase 2: the worker runs the synthetic agent inline and commits the result.
    Phase 3: the worker gathers real input data (media inventory, footage
    analysis, etc.), calls the real agent, and commits the result.
    """
    task = db.get(Task, task_id)
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "task not found")
    if task.status != TaskStatus.RUNNING:
        raise HTTPException(status.HTTP_409_CONFLICT, f"task is {task.status.value}, not RUNNING")
    if task.agent_id != req.agent_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "agent_id mismatch")

    agent = get_agent(req.agent_id)
    # Build input data from the project state (Phase 2: minimal; Phase 3: rich).
    input_data = _build_agent_input(db, task)
    result = agent.run(input_data)

    if not result.ok:
        machine.fail_task(
            db,
            task_id,
            error_type="agent_error",
            message=result.error or "agent failed",
            context={"agent_id": req.agent_id},
            agent_id=req.agent_id,
        )
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"agent failed: {result.error}")

    completed = machine.complete_task(
        db,
        task_id,
        output_json=result.output_json,
        agent_id=req.agent_id,
        config_version=req.config_version,
        input_version=req.input_version,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        cost_usd=result.cost_usd,
        validation_status=result.validation_status,
    )
    return CompleteResponse(task_id=completed.id, status=completed.status.value, output_id=completed.output_id)


class FailRequest(BaseModel):
    error_type: str
    message: str
    context: Optional[Dict[str, Any]] = None
    agent_id: str = "system"


@router.post("/{task_id}/fail", response_model=Dict[str, Any])
def fail_task(
    task_id: str,
    req: FailRequest,
    auth: str = Depends(_service_or_editor_auth),
    db: Session = Depends(get_db),
):
    """Record a task failure. The engine retries with backoff or moves to FAILED."""
    task = machine.fail_task(
        db,
        task_id,
        error_type=req.error_type,
        message=req.message,
        context=req.context,
        agent_id=req.agent_id,
    )
    return {"task_id": task.id, "status": task.status.value, "retry_count": task.retry_count}


def _build_agent_input(db: Session, task: Task) -> Dict[str, Any]:
    """Build the input dict for the agent from the project state.

    Pulls ALL upstream agent outputs by stage name, not just footage_analysis
    and editing_plan. Maps each stage's output to the expected input key so
    every agent (A04–A11) receives the data it needs.
    """
    from app.db.models import AgentOutput, Project, ProjectAsset, Render
    from app.workflow.stages import WorkflowStage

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
        # For A02 (Media Scan / Footage Analysis), pass the real scanned files.
        if task.agent_id == "A02":
            assets = db.query(ProjectAsset).filter(ProjectAsset.project_id == task.project_id).all()
            input_data["files"] = [
                {"file_path": a.file_path, "sha256": a.sha256 or ""}
                for a in assets
                if a.folder in {"02_Raw_Footage", "03_Audio", "04_Images", "05_Stock_Media"}
            ]
        # For A08 (Rights Intake / Final Rights Review), pass the asset registry.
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

    # Pull upstream agent outputs for this project (latest per stage).
    # Map every stage's output to the expected input key.
    upstream = (
        db.query(AgentOutput)
        .filter(AgentOutput.project_id == task.project_id)
        .order_by(AgentOutput.created_at.desc())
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
        # Map stage name → input key for the downstream agents.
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

    # Pass the latest render file path for post-render QC + social agents.
    if task.agent_id in ("A07", "A11"):
        latest_render = (
            db.query(Render)
            .filter(Render.project_id == task.project_id)
            .order_by(Render.created_at.desc())
            .first()
        )
        if latest_render:
            input_data["render_file_path"] = latest_render.file_path
            input_data["render_file_preset"] = latest_render.preset

    return input_data
