"""Align migrated schema with SQLAlchemy model indexes/constraints."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0004_schema_consistency"
down_revision = "0003_task10_reliability"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Project.slug is modeled as a unique index, not a separate unique
    # constraint. The initial migration created both.
    with op.batch_alter_table("projects") as batch:
        batch.drop_constraint("uq_projects_slug", type_="unique")
    # User.email is modeled with index=True and unique=True.
    op.create_index("ix_users_email", "users", ["email"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_users_email", table_name="users")
    with op.batch_alter_table("projects") as batch:
        batch.create_unique_constraint("uq_projects_slug", ["slug"])
