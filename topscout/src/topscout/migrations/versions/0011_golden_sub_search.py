"""golden sub search

Expand only: golden_sub_search, the golden-sub calculator's private re-solve results
(deleted after a day).

Revision ID: 0011
Revises: 0010
Created: 2026-10-17 12:00:00
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "golden_sub_search",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("team_id", sa.Integer(), nullable=False),
        sa.Column("round_id", sa.Integer(), nullable=False),
        sa.Column("projection_run_id", sa.Integer(), nullable=False),
        sa.Column("returns", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("subs_left", sa.SmallInteger(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'done', 'failed')", name=op.f("ck_golden_sub_search_status")
        ),
        sa.ForeignKeyConstraint(
            ["projection_run_id"],
            ["projection_run.id"],
            name=op.f("fk_golden_sub_search_projection_run_id_projection_run"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["round_id"],
            ["round.id"],
            name=op.f("fk_golden_sub_search_round_id_round"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["team_id"],
            ["team.id"],
            name=op.f("fk_golden_sub_search_team_id_team"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user.id"],
            name=op.f("fk_golden_sub_search_user_id_app_user"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_golden_sub_search")),
    )
    op.create_index(
        op.f("ix_golden_sub_search_user_id"), "golden_sub_search", ["user_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_golden_sub_search_user_id"), table_name="golden_sub_search")
    op.drop_table("golden_sub_search")
