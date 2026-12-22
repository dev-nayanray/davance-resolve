"""Photo pipeline (Phase 10): your per-photo choices, and the three photo approval types.

Adds one table and three values to the approval type; no existing data is changed. Downgrading removes the table and
the three values, and refuses (changing nothing) while any approval of a photo project still uses one of them.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0014_photo_pipeline"
down_revision = "0013_package_changes"
branch_labels = None
depends_on = None

OLD_TYPES = ("editing_plan", "final_rights_review", "final_render", "package", "publish", "color_grade", "audio_mix")
PHOTO_TYPES = ("photo_plan", "photo_edit", "photo_final")


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for value in PHOTO_TYPES:
            op.execute(f"ALTER TYPE approvaltype ADD VALUE IF NOT EXISTS '{value}'")
    json_type = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
    op.create_table(
        "photo_choices",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("photo", sa.String(64), nullable=False),
        sa.Column("field", sa.String(32), nullable=False),
        sa.Column("value", json_type, nullable=True),
        sa.Column("cleared", sa.Boolean(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("changed_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_photo_choices_project_id", "photo_choices", ["project_id"])


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        used = bind.execute(sa.text(
            "SELECT count(*) FROM approvals WHERE approval_type::text IN ('photo_plan', 'photo_edit', 'photo_final')"
        )).scalar()
        if used:
            raise RuntimeError(
                f"{used} approval(s) of photo projects still use the photo approval types; nothing was changed. "
                "Back up the database and remove those photo projects first if you really want to go back."
            )
    op.drop_index("ix_photo_choices_project_id", table_name="photo_choices")
    op.drop_table("photo_choices")
    if bind.dialect.name == "postgresql":
        # PostgreSQL cannot drop a value from an enum type, so the type is rebuilt without the three values.
        op.execute("ALTER TYPE approvaltype RENAME TO approvaltype_with_photo")
        op.execute("CREATE TYPE approvaltype AS ENUM (" + ", ".join(f"'{v}'" for v in OLD_TYPES) + ")")
        op.execute("ALTER TABLE approvals ALTER COLUMN approval_type TYPE approvaltype "
                   "USING approval_type::text::approvaltype")
        op.execute("DROP TYPE approvaltype_with_photo")
