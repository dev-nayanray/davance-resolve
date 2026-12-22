"""Transcripts: what is said in a recording, given by a person, used for its subtitles.

Adds one table; no existing data is changed.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0012_transcripts"
down_revision = "0011_edit_changes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "transcripts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("format", sa.String(8), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("cleared", sa.Boolean(), nullable=False),
        sa.Column("changed_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_transcripts_project_id", "transcripts", ["project_id"])
    op.create_index("ix_transcripts_sha256", "transcripts", ["sha256"])


def downgrade() -> None:
    op.drop_index("ix_transcripts_sha256", table_name="transcripts")
    op.drop_index("ix_transcripts_project_id", table_name="transcripts")
    op.drop_table("transcripts")
