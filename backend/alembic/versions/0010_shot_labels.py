"""Shot labels: a person's good / bad judgement of each clip, to compare with Agent 3.

Adds one table; no existing data is changed.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0010_shot_labels"
down_revision = "0009_research_and_ai_spending"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "shot_labels",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("label", sa.String(8), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("agent_verdict", sa.String(8), nullable=True),
        sa.Column("labelled_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_shot_labels_project_id", "shot_labels", ["project_id"])
    op.create_index("ix_shot_labels_sha256", "shot_labels", ["sha256"])


def downgrade() -> None:
    op.drop_index("ix_shot_labels_sha256", table_name="shot_labels")
    op.drop_index("ix_shot_labels_project_id", table_name="shot_labels")
    op.drop_table("shot_labels")
