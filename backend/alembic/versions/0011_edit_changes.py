"""Edit changes: a person's role, panel and in / out changes per clip, applied by Agent 4 on every run.

Adds one table; no existing data is changed.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0011_edit_changes"
down_revision = "0010_shot_labels"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "edit_changes",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("role", sa.String(8), nullable=True),
        sa.Column("panel", sa.String(64), nullable=True),
        sa.Column("in_seconds", sa.Float(), nullable=True),
        sa.Column("out_seconds", sa.Float(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("cleared", sa.Boolean(), nullable=False),
        sa.Column("changed_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_edit_changes_project_id", "edit_changes", ["project_id"])
    op.create_index("ix_edit_changes_sha256", "edit_changes", ["sha256"])


def downgrade() -> None:
    op.drop_index("ix_edit_changes_sha256", table_name="edit_changes")
    op.drop_index("ix_edit_changes_project_id", table_name="edit_changes")
    op.drop_table("edit_changes")
