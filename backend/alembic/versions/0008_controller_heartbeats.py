"""What each Resolve controller last reported: when, and what its probe verified.

Adds one table; no existing data is changed.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008_controller_heartbeats"
down_revision = "0007_manual_work_lock"
branch_labels = None
depends_on = None


def _json():
    return sa.types.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "controller_heartbeats",
        sa.Column("controller_id", sa.String(128), primary_key=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", _json(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("controller_heartbeats")
