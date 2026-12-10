"""built-in app filter list

Revision ID: 20261210_0005
Revises: 20261207_0004
Create Date: 2026-12-10
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261210_0005"
down_revision = "20261207_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "filter_lists",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.String(length=100), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("filter_lists")
