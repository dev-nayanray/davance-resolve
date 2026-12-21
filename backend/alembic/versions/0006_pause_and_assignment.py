"""Pausing a project and assigning a task to a person.

Adds two nullable columns; no existing data is changed.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0006_pause_and_assignment"
down_revision = "0005_agent_settings_and_modes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("projects") as batch:
        batch.add_column(sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True))
    with op.batch_alter_table("tasks") as batch:
        batch.add_column(sa.Column("assigned_to", sa.Integer(), nullable=True))
        batch.create_foreign_key("fk_tasks_assigned_to_users", "users", ["assigned_to"], ["id"], ondelete="SET NULL")


def downgrade() -> None:
    with op.batch_alter_table("tasks") as batch:
        batch.drop_constraint("fk_tasks_assigned_to_users", type_="foreignkey")
        batch.drop_column("assigned_to")
    with op.batch_alter_table("projects") as batch:
        batch.drop_column("paused_at")
