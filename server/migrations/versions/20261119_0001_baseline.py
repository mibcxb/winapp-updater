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


def upgrade() -> None:
    # Use the SQLAlchemy metadata as the single source of truth for the
    # baseline. Existing installations with tables are left untouched.
    Base.metadata.create_all(bind=op.get_bind())


def downgrade() -> None:
    Base.metadata.drop_all(bind=op.get_bind())
