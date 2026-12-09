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
    # The initial migration's Column(unique=True) also created an implicit
    # UNIQUE constraint. `alembic check` reports it as a constraint the models
    # do not declare. PostgreSQL named it users_email_key; on SQLite it is an
    # anonymous column-level UNIQUE that cannot be addressed by name.
    if op.get_bind().dialect.name == "postgresql":
        with op.batch_alter_table("users") as batch:
            batch.drop_constraint("users_email_key", type_="unique")


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        with op.batch_alter_table("users") as batch:
            batch.create_unique_constraint("users_email_key", ["email"])
    op.drop_index("ix_users_email", table_name="users")
    with op.batch_alter_table("projects") as batch:
        batch.create_unique_constraint("uq_projects_slug", ["slug"])
