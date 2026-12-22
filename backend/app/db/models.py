"""SQLAlchemy 2 models for the core tables.

Tables:
    users, projects, project_assets, tasks, agent_configs, agent_outputs,
    approvals, renders, publications, errors, events, controller_commands

Hard rules enforced here:
  - `tasks.idempotency_key` is UNIQUE (duplicate prevention).
  - `events` and `errors` are append-only (application never UPDATEs/DELETEs).
  - Original-media folders cannot be written to (enforced at the service
    layer; the Media Engine opens originals read-only).
  - Secrets are NEVER stored in any column. API keys and OAuth tokens live
    only in the PublisherWorker / LLM client environment.
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum as SAEnum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.types import JsonBIfPostgresElseJson
from app.workflow.states import ProjectStatus, TaskStatus


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ─── Enums specific to models (not workflow states) ────────────────────────


class UserRole(str, Enum):
    OWNER = "owner"
    EDITOR = "editor"
    VIEWER = "viewer"
    SERVICE = "service"


class ApprovalType(str, Enum):
    EDITING_PLAN = "editing_plan"
    FINAL_RIGHTS_REVIEW = "final_rights_review"
    FINAL_RENDER = "final_render"
    PACKAGE = "package"
    PUBLISH = "publish"
    COLOR_GRADE = "color_grade"
    AUDIO_MIX = "audio_mix"
    PHOTO_PLAN = "photo_plan"
    PHOTO_EDIT = "photo_edit"
    PHOTO_FINAL = "photo_final"


class ApprovalDecision(str, Enum):
    APPROVE = "APPROVE"
    REQUEST_CHANGES = "REQUEST_CHANGES"
    REJECT = "REJECT"


class RightsState(str, Enum):
    CLEARED = "CLEARED"
    CLEARED_WITH_ATTRIBUTION = "CLEARED_WITH_ATTRIBUTION"
    PENDING = "PENDING"
    BLOCKED = "BLOCKED"


class QCStatus(str, Enum):
    PASS = "PASS"
    PASS_WITH_WARNINGS = "PASS_WITH_WARNINGS"
    FAIL = "FAIL"
    NEEDS_OWNER_REVIEW = "NEEDS_OWNER_REVIEW"


class PublishStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    PUBLISHED = "published"
    MANUAL = "manual"
    SCHEDULED = "scheduled"
    FAILED = "failed"


class ValidationStatus(str, Enum):
    VALID = "VALID"
    INVALID = "INVALID"
    SKIPPED = "SKIPPED"


class RenderStatus(str, Enum):
    PENDING = "PENDING"
    QUEUED = "QUEUED"
    ADDING_JOB = "ADDING_JOB"
    QUEUED_IN_RESOLVE = "QUEUED_IN_RESOLVE"
    RENDERING = "RENDERING"
    VERIFYING = "VERIFYING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCEL_REQUESTED = "CANCEL_REQUESTED"
    CANCELLED = "CANCELLED"
    TIMED_OUT = "TIMED_OUT"
    NEEDS_REVIEW = "NEEDS_REVIEW"


class ControllerCommandStatus(str, Enum):
    PENDING = "PENDING"
    CLAIMED = "CLAIMED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    EXPIRED = "EXPIRED"


def _db_enum(enum_cls: type[Enum]) -> SAEnum:
    """Enum column type that persists each member's string *value*.

    SQLAlchemy's default persists member names ("OWNER"). The API, the JWT
    claims and the Alembic migrations all use the values ("owner"), so for
    enums whose names differ from their values the default does not match the
    migrated PostgreSQL type and every insert fails.
    """
    return SAEnum(enum_cls, values_callable=lambda cls: [member.value for member in cls])


# ─── 1. users ───────────────────────────────────────────────────────────────


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    role: Mapped[UserRole] = mapped_column(_db_enum(UserRole), nullable=False, default=UserRole.VIEWER)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    # Relationship: projects owned by this user
    projects: Mapped[list["Project"]] = relationship(back_populates="owner")


# ─── 2. projects ───────────────────────────────────────────────────────────


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)  # UUID
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    type: Mapped[str] = mapped_column(String(64), nullable=False)  # youtube_essay, short, documentary...
    status: Mapped[ProjectStatus] = mapped_column(
        _db_enum(ProjectStatus), nullable=False, default=ProjectStatus.CREATED
    )
    owner_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    target_platforms: Mapped[Optional[Dict[str, Any]]] = mapped_column(JsonBIfPostgresElseJson, nullable=True)
    target_duration: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # seconds
    aspect_ratio: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)  # "16:9", "9:16"
    frame_rate: Mapped[Optional[float]] = mapped_column(Float, nullable=True)  # 23.976, 24, 25, 29.97, 30, 60...
    resolution: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)  # "1920x1080"
    brief: Mapped[Optional[Dict[str, Any]]] = mapped_column(JsonBIfPostgresElseJson, nullable=True)
    root_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)  # Task 03
    folder_paths: Mapped[Optional[Dict[str, Any]]] = mapped_column(JsonBIfPostgresElseJson, nullable=True)  # Task 03
    # AUTO | MANUAL | HYBRID | CUSTOM — see app/workflow/modes.py
    operating_mode: Mapped[str] = mapped_column(String(16), default="HYBRID", server_default="HYBRID", nullable=False)
    paused_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    owner: Mapped[Optional[User]] = relationship(back_populates="projects")
    assets: Mapped[list["ProjectAsset"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    tasks: Mapped[list["Task"]] = relationship(back_populates="project", cascade="all, delete-orphan")

    __table_args__ = (Index("ix_projects_status", "status"),)


# ─── 3. project_assets ─────────────────────────────────────────────────────


class ProjectAsset(Base):
    __tablename__ = "project_assets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    folder: Mapped[str] = mapped_column(String(32), nullable=False)  # "02_Raw_Footage" etc.
    file_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    sha256: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    size: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)  # bytes
    mime: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    rights_state: Mapped[RightsState] = mapped_column(
        _db_enum(RightsState), nullable=False, default=RightsState.PENDING
    )
    evidence_pointer: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    attribution: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[Optional[Dict[str, Any]]] = mapped_column(JsonBIfPostgresElseJson, nullable=True)
    is_proxy: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)  # Task 03
    is_processed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)  # Task 03
    source_asset_id: Mapped[Optional[int]] = mapped_column(ForeignKey("project_assets.id"), nullable=True)  # Task 03: proxy/processed → source
    replaces_asset_id: Mapped[Optional[int]] = mapped_column(ForeignKey("project_assets.id"), nullable=True)  # Task 03: replacement → old
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    project: Mapped[Project] = relationship(back_populates="assets")

    __table_args__ = (
        UniqueConstraint("project_id", "file_path", name="uq_project_asset_path"),
        Index("ix_project_assets_rights", "rights_state"),
    )


# ─── 4. tasks ──────────────────────────────────────────────────────────────


class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)  # UUID
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    stage: Mapped[int] = mapped_column(Integer, nullable=False)  # WorkflowStage value
    stage_name: Mapped[str] = mapped_column(String(64), nullable=False)  # human-readable
    agent_id: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)  # "A01".."A11" or null for gates
    status: Mapped[TaskStatus] = mapped_column(
        _db_enum(TaskStatus), nullable=False, default=TaskStatus.PENDING, index=True
    )
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    input_version: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    output_id: Mapped[Optional[int]] = mapped_column(ForeignKey("agent_outputs.id"), nullable=True)
    approval_id: Mapped[Optional[int]] = mapped_column(ForeignKey("approvals.id"), nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    correction_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # Task 10 execution ownership. A claim token identifies one attempt; a
    # worker whose claim was recovered cannot heartbeat/complete/fail the
    # replacement attempt.
    claimed_by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)
    claim_token: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    claimed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    available_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    recovery_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    heartbeat_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Overrides the project's operating mode for this task only.
    mode_override: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    # Set when the owner starts a task that was held (MANUAL mode).
    owner_started: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    # Why a ready task is not being run, e.g. "waiting for the owner to start it".
    hold_reason: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    assigned_to: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", name="fk_tasks_assigned_to_users", ondelete="SET NULL"), nullable=True
    )
    # Someone is working on this step by hand: no agent runs it until the lock is released or expires.
    locked_by: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", name="fk_tasks_locked_by_users", ondelete="SET NULL"), nullable=True
    )
    locked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    lock_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    lock_note: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    project: Mapped[Project] = relationship(back_populates="tasks")
    output: Mapped[Optional["AgentOutput"]] = relationship(foreign_keys=[output_id])
    approval: Mapped[Optional["Approval"]] = relationship(foreign_keys=[approval_id])

    __table_args__ = (
        Index("ix_tasks_project_stage", "project_id", "stage"),
        Index("ix_tasks_status_heartbeat", "status", "heartbeat_at"),
        Index("ix_tasks_status_available", "status", "available_at"),
        CheckConstraint("retry_count >= 0", name="ck_tasks_retry_count_nonnegative"),
        CheckConstraint("attempt_count >= 0", name="ck_tasks_attempt_count_nonnegative"),
        CheckConstraint("recovery_count >= 0", name="ck_tasks_recovery_count_nonnegative"),
    )


# ─── 5. agent_configs ──────────────────────────────────────────────────────


class AgentConfig(Base):
    __tablename__ = "agent_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    agent_id: Mapped[str] = mapped_column(String(8), nullable=False, index=True)  # "A01".."A11"
    version: Mapped[str] = mapped_column(String(32), nullable=False)  # semver-ish
    system_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    schema_version: Mapped[str] = mapped_column(String(32), nullable=False)
    model_id: Mapped[str] = mapped_column(String(64), nullable=False)
    max_tokens: Mapped[int] = mapped_column(Integer, default=2048, nullable=False)
    temperature: Mapped[float] = mapped_column(Float, default=0.2, nullable=False)
    tool_allow_list: Mapped[Dict[str, Any]] = mapped_column(JsonBIfPostgresElseJson, nullable=False, default=dict)
    permission_scope: Mapped[Dict[str, Any]] = mapped_column(JsonBIfPostgresElseJson, nullable=False, default=dict)
    cost_cap_per_run_usd: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    cost_cap_per_project_usd: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    retry_policy: Mapped[Dict[str, Any]] = mapped_column(JsonBIfPostgresElseJson, nullable=False, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    __table_args__ = (UniqueConstraint("agent_id", "version", name="uq_agent_config_version"),)


class AgentSetting(Base):
    """Owner settings for one main agent or sub-agent of the catalogue.

    The catalogue itself (names, responsibilities, permissions) is code, in
    app/agents/catalog.py. Only what the owner may change is stored here; an
    agent without a row uses the defaults.
    """

    __tablename__ = "agent_settings"

    catalog_id: Mapped[str] = mapped_column(String(96), primary_key=True)  # "agent-05" or "agent-05/white-balance"
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true(), nullable=False)
    mode: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    # OWNER APPROVED or NEEDS REVISION; every other status comes from evidence.
    owner_verdict: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    updated_by: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


# ─── 6. agent_outputs ──────────────────────────────────────────────────────


class AgentOutput(Base):
    __tablename__ = "agent_outputs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    task_id: Mapped[Optional[str]] = mapped_column(
        ForeignKey("tasks.id", ondelete="SET NULL", use_alter=True), nullable=True
    )
    agent_id: Mapped[str] = mapped_column(String(8), nullable=False, index=True)
    config_version: Mapped[str] = mapped_column(String(32), nullable=False)
    input_version: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    # Immutable artifact version used by approvals and the shared input
    # builder. For existing workflow outputs this is the task input version
    # that produced the artifact.
    artifact_version: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    output_json: Mapped[Dict[str, Any]] = mapped_column(JsonBIfPostgresElseJson, nullable=False)
    validation_status: Mapped[ValidationStatus] = mapped_column(
        _db_enum(ValidationStatus), nullable=False, default=ValidationStatus.VALID
    )
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


# ─── 7. approvals ──────────────────────────────────────────────────────────


class Approval(Base):
    __tablename__ = "approvals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    approval_type: Mapped[ApprovalType] = mapped_column(_db_enum(ApprovalType), nullable=False)
    artifact_ref: Mapped[str] = mapped_column(String(128), nullable=False)  # e.g. "agent_outputs:42:v3"
    artifact_version: Mapped[str] = mapped_column(String(64), nullable=False)  # exact version approved
    decision: Mapped[ApprovalDecision] = mapped_column(_db_enum(ApprovalDecision), nullable=False)
    comments: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    decided_by: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "approval_type",
            "artifact_ref",
            "artifact_version",
            "decision",
            name="uq_approval_decision_artifact",
        ),
    )


# ─── 8. renders ────────────────────────────────────────────────────────────


class Render(Base):
    __tablename__ = "renders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    task_id: Mapped[Optional[str]] = mapped_column(ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True)
    preset: Mapped[str] = mapped_column(String(32), nullable=False)  # youtube_16x9, shorts_9x16, master
    file_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)  # {slug}_vNN_preset.mp4
    sha256: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    size: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    duration_seconds: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    codec: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    width: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    height: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    fps: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    qc_status: Mapped[Optional[QCStatus]] = mapped_column(_db_enum(QCStatus), nullable=True)
    # Task 10 production render lifecycle. COMPLETED is reserved for a
    # verified output file with measured metadata and a non-empty checksum.
    status: Mapped[RenderStatus] = mapped_column(
        _db_enum(RenderStatus), nullable=False, default=RenderStatus.PENDING, index=True
    )
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(191), nullable=True, unique=True, index=True)
    resolve_job_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, index=True)
    progress_percent: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    approved_artifact_refs: Mapped[Optional[Dict[str, Any]]] = mapped_column(
        JsonBIfPostgresElseJson, nullable=True
    )
    command_ids: Mapped[Optional[Dict[str, Any]]] = mapped_column(JsonBIfPostgresElseJson, nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_requested_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint("project_id", "preset", "version", name="uq_render_project_preset_version"),
        CheckConstraint("version > 0", name="ck_renders_version_positive"),
        CheckConstraint("progress_percent >= 0 AND progress_percent <= 100", name="ck_renders_progress_range"),
        CheckConstraint(
            "status != 'COMPLETED' OR (sha256 IS NOT NULL AND length(sha256) = 64 "
            "AND size IS NOT NULL AND size > 0 AND duration_seconds IS NOT NULL "
            "AND duration_seconds > 0 AND width IS NOT NULL AND width > 0 "
            "AND height IS NOT NULL AND height > 0 AND fps IS NOT NULL AND fps > 0 "
            "AND codec IS NOT NULL AND length(codec) > 0)",
            name="ck_renders_completed_metadata",
        ),
    )


# ─── 9. publications ───────────────────────────────────────────────────────


class Publication(Base):
    __tablename__ = "publications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    platform: Mapped[str] = mapped_column(String(32), nullable=False)  # youtube, facebook, instagram
    package_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    publish_status: Mapped[PublishStatus] = mapped_column(
        _db_enum(PublishStatus), nullable=False, default=PublishStatus.PENDING
    )
    scheduled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    platform_video_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


# ─── 10. errors (append-only) ─────────────────────────────────────────────


class Error(Base):
    __tablename__ = "errors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[Optional[str]] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True)
    task_id: Mapped[Optional[str]] = mapped_column(ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True, index=True)
    error_type: Mapped[str] = mapped_column(String(64), nullable=False)  # missing_media, agent_failure...
    message: Mapped[str] = mapped_column(Text, nullable=False)
    context: Mapped[Optional[Dict[str, Any]]] = mapped_column(JsonBIfPostgresElseJson, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


# ─── 11. events (append-only audit log) ───────────────────────────────────


class Event(Base):
    __tablename__ = "events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[Optional[str]] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True)
    task_id: Mapped[Optional[str]] = mapped_column(ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True, index=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)  # task_transition, approval, controller_call...
    from_state: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    to_state: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)  # user email or "worker" or "system"
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class ControllerHeartbeat(Base):
    """The last heartbeat of each Resolve controller: when, and what its workstation probe verified."""

    __tablename__ = "controller_heartbeats"

    controller_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[Optional[Dict[str, Any]]] = mapped_column(JsonBIfPostgresElseJson, nullable=True)


# ─── 12. controller_commands (reliable Resolve command outbox) ───────────


class ControllerCommand(Base):
    """One allow-listed Resolve Controller command and its acknowledgement.

    This replaces the former practice of mutating append-only ``events``
    rows to represent queue state. Events remain an audit log; this table
    owns claiming, leases, idempotency, and exact result correlation.
    """

    __tablename__ = "controller_commands"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)  # command UUID
    project_id: Mapped[Optional[str]] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    task_id: Mapped[Optional[str]] = mapped_column(
        ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True, index=True
    )
    render_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("renders.id", ondelete="SET NULL"), nullable=True, index=True
    )
    command: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    payload: Mapped[Dict[str, Any]] = mapped_column(JsonBIfPostgresElseJson, nullable=False, default=dict)
    status: Mapped[ControllerCommandStatus] = mapped_column(
        _db_enum(ControllerCommandStatus),
        nullable=False,
        default=ControllerCommandStatus.PENDING,
        index=True,
    )
    idempotency_key: Mapped[Optional[str]] = mapped_column(
        String(191), nullable=True, unique=True, index=True
    )
    claimed_by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    claim_token: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    claimed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_expires_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    result: Mapped[Optional[Dict[str, Any]]] = mapped_column(JsonBIfPostgresElseJson, nullable=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_controller_commands_status_created", "status", "created_at"),
        CheckConstraint("attempt_count >= 0", name="ck_controller_commands_attempt_nonnegative"),
    )


# ─── 13. ai_usage (spending ledger for a real AI provider) ───────────────


class AIUsageEntry(Base):
    """One call to a paid AI provider: reserved before it is sent, settled after.

    The monthly limit counts settled costs plus the estimates of calls still in flight,
    so two calls at the same moment cannot both slip past it.
    """

    __tablename__ = "ai_usage"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    purpose: Mapped[str] = mapped_column(String(64), nullable=False)  # agent id, or "research"
    project_id: Mapped[Optional[str]] = mapped_column(String(36), nullable=True, index=True)
    # RESERVED (sent, not settled), OK, FAILED (the provider answered with an error), REFUSED (over the limit, not sent)
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    estimated_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


# ─── 14. research_sources and research_reports ────────────────────────────


class ResearchSource(Base):
    """One source in a project's research: where a finding comes from, and what may be done with it."""

    __tablename__ = "research_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    reference: Mapped[str] = mapped_column(String(1000), nullable=False)  # URL, or a citation for a book or archive
    publisher: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False, default="web")  # web, book, article, archive, interview, other
    origin: Mapped[str] = mapped_column(String(32), nullable=False, default="owner")  # owner, wikipedia
    researched_on: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    # UNCHECKED, RELIABLE, QUESTIONABLE: set by a person, never by the AI
    verification_status: Mapped[str] = mapped_column(String(16), nullable=False, default="UNCHECKED")
    license_type: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    usage_restrictions: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    attribution: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # confidence and uncertainty notes
    text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # what the source says; quotes are checked against it
    created_by: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class ResearchReport(Base):
    """One version of a project's research report. Its sources are copied in when it is made,
    so a report never changes after the fact; a new run makes a new version."""

    __tablename__ = "research_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    brief: Mapped[Dict[str, Any]] = mapped_column(JsonBIfPostgresElseJson, nullable=False, default=dict)
    # QUEUED, RUNNING, DONE, FAILED
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="QUEUED", index=True)
    claim_token: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    made_by: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    result: Mapped[Optional[Dict[str, Any]]] = mapped_column(JsonBIfPostgresElseJson, nullable=True)
    # None until the owner decides: APPROVED (agents may use it) or REJECTED
    decision: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    decision_comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    decided_by: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    __table_args__ = (UniqueConstraint("project_id", "version", name="uq_research_reports_project_version"),)


class ShotLabel(Base):
    """The owner's or an editor's judgement of one clip: GOOD, BAD, or CLEARED (label taken back).

    Every label is a new row, so the history stays; the newest row for a clip is its label. Used to compare
    Agent 3's shot check with a person's judgement.
    """

    __tablename__ = "shot_labels"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    label: Mapped[str] = mapped_column(String(8), nullable=False)  # GOOD, BAD, CLEARED
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # what Agent 3 said when the label was given, so later re-runs do not rewrite the comparison
    agent_verdict: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)
    labelled_by: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class EditChange(Base):
    """A person's change to how Agent 4 uses one clip: role, storyboard panel, in and out points.

    Every change is a new row, so the history stays; the newest row for a clip is the change in force, and a row
    with `cleared` set takes it back. Agent 4 applies the changes in force every time it makes the edit.
    """

    __tablename__ = "edit_changes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    role: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)  # A_ROLL, B_ROLL, EXCLUDE or none
    panel: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)  # a plan section id
    in_seconds: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    out_seconds: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    cleared: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    changed_by: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class Transcript(Base):
    """What is said in one recording, given by a person on the Finish page (SRT, WebVTT or plain text).

    Every save is a new row, so the history stays; the newest row for a recording is in force, and a
    row with `cleared` set takes it back. The audio step uses it for that recording's subtitles.
    """

    __tablename__ = "transcripts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    format: Mapped[str] = mapped_column(String(8), nullable=False)  # srt, vtt or text
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    cleared: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    changed_by: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class PackageChange(Base):
    """A person's change to the publishing package (Agent 10), from the Review page.

    `field` is one of: title, description, tags, chapter_title (with `key` = the section id), require_words,
    avoid_words, add_keywords, remove_keywords. Every change is a new row, so the history stays; the newest row for a
    (field, key) is in force, and a row with `cleared` set takes it back. Agent 10 applies the changes in force every
    time it runs. `revision` marks a change sent with a revision request.
    """

    __tablename__ = "package_changes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    field: Mapped[str] = mapped_column(String(32), nullable=False)
    key: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    value: Mapped[Any] = mapped_column(JsonBIfPostgresElseJson, nullable=True)
    cleared: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    revision: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    changed_by: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class PhotoChoice(Base):
    """A person's choice for one photo, or for the whole photo project, from the Photos page (Phase 10).

    `photo` is the original's SHA-256, or "*" for the whole project. `field` is one of the fields in
    `app.photo.choices.FIELDS` (keep, look, crop, retouch, background, formats, text...). Every change is a new row,
    so the history stays; the newest row for a (photo, field) is in force, and a row with `cleared` set takes it back.
    The photo agents apply the choices in force every time they run.
    """

    __tablename__ = "photo_choices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    photo: Mapped[str] = mapped_column(String(64), nullable=False, default="*")
    field: Mapped[str] = mapped_column(String(32), nullable=False)
    value: Mapped[Any] = mapped_column(JsonBIfPostgresElseJson, nullable=True)
    cleared: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    changed_by: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
