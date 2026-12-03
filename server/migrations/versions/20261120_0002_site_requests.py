"""site requests quarantine table

Revision ID: 20261120_0002
Revises: 20261119_0001
Create Date: 2026-11-20
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261120_0002"
down_revision = "20261119_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "site_requests",
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column("display_name", sa.String(length=300), nullable=False),
        sa.Column("publisher", sa.String(length=300), nullable=True),
        sa.Column("product_name", sa.String(length=300), nullable=True),
        sa.Column("exe_name", sa.String(length=300), nullable=True),
        sa.Column("version", sa.String(length=100), nullable=True),
        sa.Column("url", sa.String(length=500), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("submitter_hash", sa.String(length=64), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_site_requests_status", "site_requests", ["status"])
    op.create_index("ix_site_requests_submitter_hash", "site_requests", ["submitter_hash"])


def downgrade() -> None:
    op.drop_index("ix_site_requests_submitter_hash", table_name="site_requests")
    op.drop_index("ix_site_requests_status", table_name="site_requests")
    op.drop_table("site_requests")
