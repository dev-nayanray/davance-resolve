"""Add root_path + folder_paths to projects table.

Adds:
  - projects.root_path (String, nullable) — the project's storage root.
  - projects.folder_paths (JSONB/JSON, nullable) — the folder paths keyed by folder name.

Rollback: drops the two columns. Existing records are preserved; the new
columns are nullable so old rows work without modification.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002_add_project_paths"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def _json_type():
    return sa.types.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    # Projects: root_path + folder_paths
    op.add_column("projects", sa.Column("root_path", sa.String(1024), nullable=True))
    op.add_column("projects", sa.Column("folder_paths", _json_type(), nullable=True))

    # Project assets: proxy/processed tracking + replacement
    op.add_column("project_assets", sa.Column("is_proxy", sa.Boolean, nullable=False, server_default=sa.false()))
    op.add_column("project_assets", sa.Column("is_processed", sa.Boolean, nullable=False, server_default=sa.false()))
    with op.batch_alter_table("project_assets") as batch:
        batch.add_column(sa.Column("source_asset_id", sa.Integer, sa.ForeignKey("project_assets.id", name="fk_project_assets_source_asset_id"), nullable=True))
        batch.add_column(sa.Column("replaces_asset_id", sa.Integer, sa.ForeignKey("project_assets.id", name="fk_project_assets_replaces_asset_id"), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("project_assets") as batch:
        batch.drop_column("replaces_asset_id")
        batch.drop_column("source_asset_id")
    op.drop_column("project_assets", "is_processed")
    op.drop_column("project_assets", "is_proxy")
    op.drop_column("projects", "folder_paths")
    op.drop_column("projects", "root_path")
