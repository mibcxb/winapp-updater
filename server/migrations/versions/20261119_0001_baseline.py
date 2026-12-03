"""baseline schema

Revision ID: 20261119_0001
Revises:
Create Date: 2026-11-19
"""

from __future__ import annotations

from alembic import op

from app import models  # noqa: F401
from app.db import Base

revision = "20261119_0001"
down_revision = None
branch_labels = None
depends_on = None


def _baseline_tables():
    # site_requests is owned by the next migration; the baseline represents
    # the schema before that table existed.
    return [table for table in Base.metadata.sorted_tables if table.name != "site_requests"]


def upgrade() -> None:
    Base.metadata.create_all(bind=op.get_bind(), tables=_baseline_tables())


def downgrade() -> None:
    Base.metadata.drop_all(bind=op.get_bind(), tables=list(reversed(_baseline_tables())))
