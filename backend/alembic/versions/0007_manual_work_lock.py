"""A lock on a step while someone works on it by hand.

Adds four nullable columns to tasks; no existing data is changed.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0007_manual_work_lock"
down_revision = "0006_pause_and_assignment"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("tasks") as batch:
        batch.add_column(sa.Column("locked_by", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("lock_expires_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("lock_note", sa.String(500), nullable=True))
        batch.create_foreign_key("fk_tasks_locked_by_users", "users", ["locked_by"], ["id"], ondelete="SET NULL")


def downgrade() -> None:
    with op.batch_alter_table("tasks") as batch:
        batch.drop_constraint("fk_tasks_locked_by_users", type_="foreignkey")
        batch.drop_column("lock_note")
        batch.drop_column("lock_expires_at")
        batch.drop_column("locked_at")
        batch.drop_column("locked_by")
