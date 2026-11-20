"""site requests quarantine table

Revision ID: 20261120_0002
Revises: 20261119_0001
Create Date: 2026-11-20
"""

from __future__ import annotations

from alembic import op

from app import models  # noqa: F401
from app.db import Base

revision = "20261120_0002"
down_revision = "20261119_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # create_all is checkfirst: fresh databases may already have the table
    # from the baseline metadata, existing databases get it here.
    Base.metadata.create_all(bind=op.get_bind())


def downgrade() -> None:
    op.drop_table("site_requests")
