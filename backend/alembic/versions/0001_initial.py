"""Initial migration: create all 11 core tables.

Generated from the SQLAlchemy 2 models in app/db/models.py. This migration
is the source of truth for the production schema; run with:

    alembic upgrade head

Tables are created in dependency order. The `tasks` ↔ `agent_outputs` circular
foreign key is handled by creating `agent_outputs` without the `task_id` FK,
then adding it via ALTER TABLE after `tasks` exists.

Downgrading drops all tables (use with care; production backups are required).
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def _json_type():
    """JSONB on Postgres, JSON elsewhere."""
    return sa.types.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    # 1. users (no FKs)
    op.create_table(
        "users",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("email", sa.String(255), unique=True, nullable=False),
        sa.Column("role", sa.Enum("owner", "editor", "viewer", "service", name="userrole"), nullable=False),
        sa.Column("hashed_password", sa.String(255), nullable=False),
        sa.Column("display_name", sa.String(255), nullable=True),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
    )

    # 2. projects (FK to users)
    op.create_table(
        "projects",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("slug", sa.String(255), nullable=False),
        sa.Column("type", sa.String(64), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "CREATED", "MEDIA_RECEIVED", "ANALYZING", "PLANNING", "EDITING",
                "COLOR", "FUSION", "AUDIO", "RIGHTS_REVIEW", "QC", "EXPORTING",
                "READY_FOR_APPROVAL", "APPROVED", "PUBLISHED", "COMPLETED", "FAILED", "NEEDS_REVIEW",
                name="projectstatus",
            ),
            nullable=False,
            server_default="CREATED",
        ),
        sa.Column("owner_id", sa.Integer, sa.ForeignKey("users.id"), nullable=True),
        sa.Column("target_platforms", _json_type(), nullable=True),
        sa.Column("target_duration", sa.Integer, nullable=True),
        sa.Column("aspect_ratio", sa.String(16), nullable=True),
        sa.Column("frame_rate", sa.Float, nullable=True),
        sa.Column("resolution", sa.String(16), nullable=True),
        sa.Column("brief", _json_type(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("slug", name="uq_projects_slug"),
    )
    op.create_index("ix_projects_slug", "projects", ["slug"], unique=True)
    op.create_index("ix_projects_status", "projects", ["status"])

    # 3. project_assets (FK to projects)
    op.create_table(
        "project_assets",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("folder", sa.String(32), nullable=False),
        sa.Column("file_path", sa.String(1024), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=True),
        sa.Column("size", sa.BigInteger, nullable=True),
        sa.Column("mime", sa.String(128), nullable=True),
        sa.Column(
            "rights_state",
            sa.Enum("CLEARED", "CLEARED_WITH_ATTRIBUTION", "PENDING", "BLOCKED", name="rightsstate"),
            nullable=False,
            server_default="PENDING",
        ),
        sa.Column("evidence_pointer", sa.String(1024), nullable=True),
        sa.Column("attribution", sa.Text, nullable=True),
        sa.Column("metadata_json", _json_type(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("project_id", "file_path", name="uq_project_asset_path"),
    )
    op.create_index("ix_project_assets_project_id", "project_assets", ["project_id"])
    op.create_index("ix_project_assets_sha256", "project_assets", ["sha256"])
    op.create_index("ix_project_assets_rights", "project_assets", ["rights_state"])

    # 4. approvals (FK to projects, users)
    op.create_table(
        "approvals",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "approval_type",
            sa.Enum(
                "editing_plan", "final_rights_review", "final_render", "package", "publish",
                "color_grade", "audio_mix",
                name="approvaltype",
            ),
            nullable=False,
        ),
        sa.Column("artifact_ref", sa.String(128), nullable=False),
        sa.Column("artifact_version", sa.String(64), nullable=False),
        sa.Column(
            "decision",
            sa.Enum("APPROVE", "REQUEST_CHANGES", "REJECT", name="approvaldecision"),
            nullable=False,
        ),
        sa.Column("comments", sa.Text, nullable=True),
        sa.Column("decided_by", sa.Integer, sa.ForeignKey("users.id"), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_approvals_project_id", "approvals", ["project_id"])

    # 5. agent_outputs (FK to projects; task_id FK added later via ALTER)
    op.create_table(
        "agent_outputs",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("task_id", sa.String(36), nullable=True),  # FK added below after tasks exists
        sa.Column("agent_id", sa.String(8), nullable=False),
        sa.Column("config_version", sa.String(32), nullable=False),
        sa.Column("input_version", sa.String(64), nullable=True),
        sa.Column("output_json", _json_type(), nullable=False),
        sa.Column(
            "validation_status",
            sa.Enum("VALID", "INVALID", "SKIPPED", name="validationstatus"),
            nullable=False,
            server_default="VALID",
        ),
        sa.Column("prompt_tokens", sa.Integer, nullable=False, server_default="0"),
        sa.Column("completion_tokens", sa.Integer, nullable=False, server_default="0"),
        sa.Column("cost_usd", sa.Float, nullable=False, server_default="0"),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_agent_outputs_project_id", "agent_outputs", ["project_id"])
    op.create_index("ix_agent_outputs_agent_id", "agent_outputs", ["agent_id"])

    # 6. tasks (FK to projects, agent_outputs, approvals)
    op.create_table(
        "tasks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("stage", sa.Integer, nullable=False),
        sa.Column("stage_name", sa.String(64), nullable=False),
        sa.Column("agent_id", sa.String(8), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "PENDING", "QUEUED", "RUNNING", "SUCCEEDED", "WAITING_APPROVAL", "APPROVED",
                "CHANGES_REQUESTED", "REJECTED", "FAILED", "BLOCKED", "NEEDS_REVIEW",
                "SUPERSEDED", "CANCELLED",
                name="taskstatus",
            ),
            nullable=False,
            server_default="PENDING",
        ),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("input_version", sa.String(64), nullable=True),
        sa.Column("output_id", sa.Integer, sa.ForeignKey("agent_outputs.id"), nullable=True),
        sa.Column("approval_id", sa.Integer, sa.ForeignKey("approvals.id"), nullable=True),
        sa.Column("retry_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("correction_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cost_usd", sa.Float, nullable=False, server_default="0"),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("idempotency_key", name="uq_tasks_idempotency_key"),
    )
    op.create_index("ix_tasks_project_id", "tasks", ["project_id"])
    op.create_index("ix_tasks_status", "tasks", ["status"])
    op.create_index("ix_tasks_project_stage", "tasks", ["project_id", "stage"])
    op.create_index("ix_tasks_status_heartbeat", "tasks", ["status", "heartbeat_at"])

    # 7. Add the circular FK: agent_outputs.task_id → tasks.id. Batch mode
    # is required for SQLite, which cannot alter constraints in place.
    with op.batch_alter_table("agent_outputs") as batch:
        batch.create_foreign_key(
            "fk_agent_outputs_task_id",
            "tasks",
            ["task_id"],
            ["id"],
            ondelete="SET NULL",
        )

    # 8. renders (FK to projects, tasks)
    op.create_table(
        "renders",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("task_id", sa.String(36), sa.ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True),
        sa.Column("preset", sa.String(32), nullable=False),
        sa.Column("file_path", sa.String(1024), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=True),
        sa.Column("size", sa.BigInteger, nullable=True),
        sa.Column("duration_seconds", sa.Float, nullable=True),
        sa.Column("codec", sa.String(64), nullable=True),
        sa.Column("width", sa.Integer, nullable=True),
        sa.Column("height", sa.Integer, nullable=True),
        sa.Column("fps", sa.Float, nullable=True),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column(
            "qc_status",
            sa.Enum("PASS", "PASS_WITH_WARNINGS", "FAIL", "NEEDS_OWNER_REVIEW", name="qcstatus"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_renders_project_id", "renders", ["project_id"])
    op.create_index("ix_renders_sha256", "renders", ["sha256"])

    # 9. publications (FK to projects)
    op.create_table(
        "publications",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("platform", sa.String(32), nullable=False),
        sa.Column("package_path", sa.String(1024), nullable=True),
        sa.Column(
            "publish_status",
            sa.Enum("pending", "approved", "published", "manual", "scheduled", "failed", name="publishstatus"),
            nullable=False,
            server_default="pending",
        ),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("platform_video_id", sa.String(255), nullable=True),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_publications_project_id", "publications", ["project_id"])

    # 10. agent_configs
    op.create_table(
        "agent_configs",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("agent_id", sa.String(8), nullable=False),
        sa.Column("version", sa.String(32), nullable=False),
        sa.Column("system_prompt", sa.Text, nullable=False),
        sa.Column("schema_version", sa.String(32), nullable=False),
        sa.Column("model_id", sa.String(64), nullable=False),
        sa.Column("max_tokens", sa.Integer, nullable=False, server_default="2048"),
        sa.Column("temperature", sa.Float, nullable=False, server_default="0.2"),
        sa.Column("tool_allow_list", _json_type(), nullable=False),
        sa.Column("permission_scope", _json_type(), nullable=False),
        sa.Column("cost_cap_per_run_usd", sa.Float, nullable=True),
        sa.Column("cost_cap_per_project_usd", sa.Float, nullable=True),
        sa.Column("retry_policy", _json_type(), nullable=False),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("agent_id", "version", name="uq_agent_config_version"),
    )
    op.create_index("ix_agent_configs_agent_id", "agent_configs", ["agent_id"])

    # 11. errors (append-only)
    op.create_table(
        "errors",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True),
        sa.Column("task_id", sa.String(36), sa.ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True),
        sa.Column("error_type", sa.String(64), nullable=False),
        sa.Column("message", sa.Text, nullable=False),
        sa.Column("context", _json_type(), nullable=True),
        sa.Column("retry_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_errors_project_id", "errors", ["project_id"])
    op.create_index("ix_errors_task_id", "errors", ["task_id"])

    # 12. events (append-only audit log)
    op.create_table(
        "events",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True),
        sa.Column("task_id", sa.String(36), sa.ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("from_state", sa.String(32), nullable=True),
        sa.Column("to_state", sa.String(32), nullable=True),
        sa.Column("by", sa.String(128), nullable=True),
        sa.Column("reason", sa.Text, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_events_project_id", "events", ["project_id"])
    op.create_index("ix_events_task_id", "events", ["task_id"])


def downgrade() -> None:
    # Drop the circular tasks <-> agent_outputs FK first (added in step 7 of
    # the upgrade). On PostgreSQL neither table can be dropped while the
    # other's foreign key still references it. Batch mode covers SQLite.
    with op.batch_alter_table("agent_outputs") as batch:
        batch.drop_constraint("fk_agent_outputs_task_id", type_="foreignkey")

    op.drop_table("events")
    op.drop_table("errors")
    op.drop_table("agent_configs")
    op.drop_table("publications")
    op.drop_table("renders")
    op.drop_table("tasks")
    op.drop_table("agent_outputs")
    op.drop_table("approvals")
    op.drop_table("project_assets")
    op.drop_table("projects")
    op.drop_table("users")
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for enum_name in (
            "publishstatus",
            "qcstatus",
            "taskstatus",
            "validationstatus",
            "approvaldecision",
            "approvaltype",
            "rightsstate",
            "projectstatus",
            "userrole",
        ):
            sa.Enum(name=enum_name).drop(bind, checkfirst=True)
