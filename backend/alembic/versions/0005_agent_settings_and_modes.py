"""Operating modes, owner-started tasks and per-agent owner settings.

Adds columns and one table; no existing data is changed. Existing projects get
HYBRID, which is how they already behaved.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005_agent_settings_and_modes"
down_revision = "0004_schema_consistency"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("projects") as batch:
        batch.add_column(sa.Column("operating_mode", sa.String(16), nullable=False, server_default="HYBRID"))
    with op.batch_alter_table("tasks") as batch:
        batch.add_column(sa.Column("mode_override", sa.String(16), nullable=True))
        batch.add_column(sa.Column("owner_started", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.add_column(sa.Column("hold_reason", sa.String(255), nullable=True))
    op.create_table(
        "agent_settings",
        sa.Column("catalog_id", sa.String(96), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("mode", sa.String(16), nullable=True),
        sa.Column("owner_verdict", sa.String(32), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("updated_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("agent_settings")
    with op.batch_alter_table("tasks") as batch:
        batch.drop_column("hold_reason")
        batch.drop_column("owner_started")
        batch.drop_column("mode_override")
    with op.batch_alter_table("projects") as batch:
        batch.drop_column("operating_mode")
