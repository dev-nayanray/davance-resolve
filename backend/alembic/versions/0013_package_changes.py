"""Package changes: a person's overrides and revision words for the publishing package (Agent 10).

Adds one table; no existing data is changed.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0013_package_changes"
down_revision = "0012_transcripts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    json_type = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
    op.create_table(
        "package_changes",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("field", sa.String(32), nullable=False),
        sa.Column("key", sa.String(64), nullable=False),
        sa.Column("value", json_type, nullable=True),
        sa.Column("cleared", sa.Boolean(), nullable=False),
        sa.Column("revision", sa.Boolean(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("changed_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_package_changes_project_id", "package_changes", ["project_id"])


def downgrade() -> None:
    op.drop_index("ix_package_changes_project_id", table_name="package_changes")
    op.drop_table("package_changes")
