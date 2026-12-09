"""Task 10 production integration reliability.

Adds worker claim ownership/attempt recovery fields, immutable agent
artifact versions, a verified render lifecycle, approval uniqueness, and
the reliable Resolve controller command outbox.

Existing renders are backfilled conservatively: only rows with complete
measured metadata become COMPLETED; incomplete legacy rows become
NEEDS_REVIEW rather than being treated as successful exports.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003_task10_reliability"
down_revision = "0002_add_project_paths"
branch_labels = None
depends_on = None


RENDER_STATUSES = (
    "PENDING",
    "QUEUED",
    "ADDING_JOB",
    "QUEUED_IN_RESOLVE",
    "RENDERING",
    "VERIFYING",
    "COMPLETED",
    "FAILED",
    "CANCEL_REQUESTED",
    "CANCELLED",
    "TIMED_OUT",
    "NEEDS_REVIEW",
)
COMMAND_STATUSES = ("PENDING", "CLAIMED", "COMPLETED", "FAILED", "EXPIRED")


def _json_type():
    return sa.types.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    # Worker ownership and recovery.
    op.add_column("tasks", sa.Column("claimed_by", sa.String(128), nullable=True))
    op.add_column("tasks", sa.Column("claim_token", sa.String(64), nullable=True))
    op.add_column("tasks", sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("tasks", sa.Column("available_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "tasks", sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0")
    )
    op.add_column(
        "tasks", sa.Column("recovery_count", sa.Integer(), nullable=False, server_default="0")
    )
    op.create_index("ix_tasks_claimed_by", "tasks", ["claimed_by"])
    op.create_index("ix_tasks_claim_token", "tasks", ["claim_token"])
    op.create_index("ix_tasks_available_at", "tasks", ["available_at"])
    op.create_index("ix_tasks_status_available", "tasks", ["status", "available_at"])
    with op.batch_alter_table("tasks") as batch:
        batch.create_check_constraint("ck_tasks_retry_count_nonnegative", "retry_count >= 0")
        batch.create_check_constraint("ck_tasks_attempt_count_nonnegative", "attempt_count >= 0")
        batch.create_check_constraint("ck_tasks_recovery_count_nonnegative", "recovery_count >= 0")

    # Immutable artifact version.
    op.add_column("agent_outputs", sa.Column("artifact_version", sa.String(64), nullable=True))
    op.execute("UPDATE agent_outputs SET artifact_version = input_version WHERE artifact_version IS NULL")
    op.create_index("ix_agent_outputs_artifact_version", "agent_outputs", ["artifact_version"])

    # Concurrent identical approvals cannot both be recorded.
    with op.batch_alter_table("approvals") as batch:
        batch.create_unique_constraint(
            "uq_approval_decision_artifact",
            ["project_id", "approval_type", "artifact_ref", "artifact_version", "decision"],
        )

    # Verified render lifecycle. create_table() creates sa.Enum types itself
    # (see controller_commands below), but add_column() does not, so the
    # PostgreSQL type must be created explicitly first. On SQLite sa.Enum is
    # non-native and there is nothing to create.
    render_status = sa.Enum(*RENDER_STATUSES, name="renderstatus")
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        render_status.create(bind, checkfirst=True)
    op.add_column("renders", sa.Column("status", render_status, nullable=True))
    op.add_column("renders", sa.Column("idempotency_key", sa.String(191), nullable=True))
    op.add_column("renders", sa.Column("resolve_job_id", sa.String(255), nullable=True))
    op.add_column(
        "renders", sa.Column("progress_percent", sa.Float(), nullable=False, server_default="0")
    )
    op.add_column("renders", sa.Column("error", sa.Text(), nullable=True))
    op.add_column("renders", sa.Column("approved_artifact_refs", _json_type(), nullable=True))
    op.add_column("renders", sa.Column("command_ids", _json_type(), nullable=True))
    op.add_column("renders", sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("renders", sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("renders", sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("renders", sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "renders",
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    # PostgreSQL has no implicit assignment cast from text to an enum, so the
    # CASE result must be cast explicitly. SQLite has no native enum type.
    render_status_cast = "::renderstatus" if bind.dialect.name == "postgresql" else ""
    op.execute(
        f"""
        UPDATE renders
        SET status = CASE
            WHEN sha256 IS NOT NULL AND length(sha256) = 64
             AND size IS NOT NULL AND size > 0
             AND duration_seconds IS NOT NULL AND duration_seconds > 0
             AND width IS NOT NULL AND width > 0
             AND height IS NOT NULL AND height > 0
             AND fps IS NOT NULL AND fps > 0
             AND codec IS NOT NULL AND length(codec) > 0
            THEN 'COMPLETED'
            ELSE 'NEEDS_REVIEW'
        END{render_status_cast},
        progress_percent = CASE
            WHEN sha256 IS NOT NULL AND length(sha256) = 64
             AND size IS NOT NULL AND size > 0
             AND duration_seconds IS NOT NULL AND duration_seconds > 0
            THEN 100
            ELSE 0
        END,
        completed_at = CASE
            WHEN sha256 IS NOT NULL AND length(sha256) = 64
             AND size IS NOT NULL AND size > 0
             AND duration_seconds IS NOT NULL AND duration_seconds > 0
            THEN created_at
            ELSE NULL
        END
        """
    )
    with op.batch_alter_table("renders") as batch:
        batch.alter_column("status", existing_type=render_status, nullable=False)
        batch.create_unique_constraint(
            "uq_render_project_preset_version", ["project_id", "preset", "version"]
        )
        batch.create_check_constraint("ck_renders_version_positive", "version > 0")
        batch.create_check_constraint(
            "ck_renders_progress_range", "progress_percent >= 0 AND progress_percent <= 100"
        )
        batch.create_check_constraint(
            "ck_renders_completed_metadata",
            "status != 'COMPLETED' OR (sha256 IS NOT NULL AND length(sha256) = 64 "
            "AND size IS NOT NULL AND size > 0 AND duration_seconds IS NOT NULL "
            "AND duration_seconds > 0 AND width IS NOT NULL AND width > 0 "
            "AND height IS NOT NULL AND height > 0 AND fps IS NOT NULL AND fps > 0 "
            "AND codec IS NOT NULL AND length(codec) > 0)",
        )
    op.create_index("ix_renders_status", "renders", ["status"])
    op.create_index("ix_renders_idempotency_key", "renders", ["idempotency_key"], unique=True)
    op.create_index("ix_renders_resolve_job_id", "renders", ["resolve_job_id"])

    # Reliable Resolve command outbox. Events remain append-only audit rows.
    command_status = sa.Enum(*COMMAND_STATUSES, name="controllercommandstatus")
    op.create_table(
        "controller_commands",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "project_id",
            sa.String(36),
            sa.ForeignKey("projects.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "task_id",
            sa.String(36),
            sa.ForeignKey("tasks.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "render_id",
            sa.Integer(),
            sa.ForeignKey("renders.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("command", sa.String(64), nullable=False),
        sa.Column("payload", _json_type(), nullable=False, server_default="{}"),
        sa.Column("status", command_status, nullable=False, server_default="PENDING"),
        sa.Column("idempotency_key", sa.String(191), nullable=True),
        sa.Column("claimed_by", sa.String(128), nullable=True),
        sa.Column("claim_token", sa.String(64), nullable=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("result", _json_type(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "attempt_count >= 0", name="ck_controller_commands_attempt_nonnegative"
        ),
    )
    op.create_index("ix_controller_commands_project_id", "controller_commands", ["project_id"])
    op.create_index("ix_controller_commands_task_id", "controller_commands", ["task_id"])
    op.create_index("ix_controller_commands_render_id", "controller_commands", ["render_id"])
    op.create_index("ix_controller_commands_command", "controller_commands", ["command"])
    op.create_index("ix_controller_commands_status", "controller_commands", ["status"])
    op.create_index(
        "ix_controller_commands_idempotency_key",
        "controller_commands",
        ["idempotency_key"],
        unique=True,
    )
    op.create_index("ix_controller_commands_claim_token", "controller_commands", ["claim_token"])
    op.create_index(
        "ix_controller_commands_lease_expires_at", "controller_commands", ["lease_expires_at"]
    )
    op.create_index(
        "ix_controller_commands_status_created",
        "controller_commands",
        ["status", "created_at"],
    )


def downgrade() -> None:
    op.drop_table("controller_commands")

    op.drop_index("ix_renders_resolve_job_id", table_name="renders")
    op.drop_index("ix_renders_idempotency_key", table_name="renders")
    op.drop_index("ix_renders_status", table_name="renders")
    with op.batch_alter_table("renders") as batch:
        batch.drop_constraint("ck_renders_completed_metadata", type_="check")
        batch.drop_constraint("ck_renders_progress_range", type_="check")
        batch.drop_constraint("ck_renders_version_positive", type_="check")
        batch.drop_constraint("uq_render_project_preset_version", type_="unique")
        batch.drop_column("updated_at")
        batch.drop_column("cancelled_at")
        batch.drop_column("cancel_requested_at")
        batch.drop_column("completed_at")
        batch.drop_column("started_at")
        batch.drop_column("command_ids")
        batch.drop_column("approved_artifact_refs")
        batch.drop_column("error")
        batch.drop_column("progress_percent")
        batch.drop_column("resolve_job_id")
        batch.drop_column("idempotency_key")
        batch.drop_column("status")

    with op.batch_alter_table("approvals") as batch:
        batch.drop_constraint("uq_approval_decision_artifact", type_="unique")

    op.drop_index("ix_agent_outputs_artifact_version", table_name="agent_outputs")
    op.drop_column("agent_outputs", "artifact_version")

    with op.batch_alter_table("tasks") as batch:
        batch.drop_constraint("ck_tasks_recovery_count_nonnegative", type_="check")
        batch.drop_constraint("ck_tasks_attempt_count_nonnegative", type_="check")
        batch.drop_constraint("ck_tasks_retry_count_nonnegative", type_="check")
    op.drop_index("ix_tasks_status_available", table_name="tasks")
    op.drop_index("ix_tasks_available_at", table_name="tasks")
    op.drop_index("ix_tasks_claim_token", table_name="tasks")
    op.drop_index("ix_tasks_claimed_by", table_name="tasks")
    op.drop_column("tasks", "recovery_count")
    op.drop_column("tasks", "attempt_count")
    op.drop_column("tasks", "available_at")
    op.drop_column("tasks", "claimed_at")
    op.drop_column("tasks", "claim_token")
    op.drop_column("tasks", "claimed_by")

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        sa.Enum(name="controllercommandstatus").drop(bind, checkfirst=True)
        sa.Enum(name="renderstatus").drop(bind, checkfirst=True)
