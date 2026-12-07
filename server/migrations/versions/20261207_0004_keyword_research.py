"""keyword research tables

Revision ID: 20261207_0004
Revises: 20261204_0003
Create Date: 2026-12-07
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261207_0004"
down_revision = "20261204_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "keyword_searches",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("keyword", sa.String(length=200), nullable=False),
        sa.Column("normalized", sa.String(length=200), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_analyzed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_keyword_searches_normalized",
        "keyword_searches",
        ["normalized"],
        unique=True,
    )
    op.create_index(
        "ix_keyword_searches_last_seen_at",
        "keyword_searches",
        ["last_seen_at"],
    )

    op.create_table(
        "keyword_research_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("run_date", sa.String(length=10), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("stats", sa.JSON(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_keyword_research_runs_run_date",
        "keyword_research_runs",
        ["run_date"],
        unique=True,
    )

    op.create_table(
        "keyword_research",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "run_id",
            sa.Integer(),
            sa.ForeignKey("keyword_research_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("keyword", sa.String(length=200), nullable=False),
        sa.Column("normalized", sa.String(length=200), nullable=False),
        sa.Column("decision", sa.String(length=20), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("queries", sa.JSON(), nullable=False),
        sa.Column("candidates", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_keyword_research_run_id", "keyword_research", ["run_id"])
    op.create_index("ix_keyword_research_normalized", "keyword_research", ["normalized"])
    op.create_index("ix_keyword_research_status", "keyword_research", ["status"])


def downgrade() -> None:
    op.drop_table("keyword_research")
    op.drop_table("keyword_research_runs")
    op.drop_table("keyword_searches")
