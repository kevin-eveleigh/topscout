"""the weekly rebuild (slice 8, round mode)

Expand only: team.rebuild_choices (Altijd / Nooit kiezen, carried over between rounds,
W17) and round_rebuild, one row per team and free round: the revision every write checks
(R11), a corrected base 18 ("aanpassen", R3), the last good draft (R4), the adopted 18
(W6, W9), the checklist's ticks (W5, R9) and notes (W17, R10).

Revision ID: 0016
Revises: 0015
Created: 2026-12-12 13:00:00
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "team",
        sa.Column(
            "rebuild_choices", JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
    )
    op.create_table(
        "round_rebuild",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("team_id", sa.Integer(), nullable=False),
        sa.Column("round_id", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("base_roster_id", sa.Integer(), nullable=True),
        sa.Column("draft", JSONB(), nullable=True),
        sa.Column("adopted", JSONB(), nullable=True),
        sa.Column("ticks", JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("steps", JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("notes", JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("lineup_cleared_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["base_roster_id"],
            ["team_roster.id"],
            name=op.f("fk_round_rebuild_base_roster_id_team_roster"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["round_id"],
            ["round.id"],
            name=op.f("fk_round_rebuild_round_id_round"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["team_id"],
            ["team.id"],
            name=op.f("fk_round_rebuild_team_id_team"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_round_rebuild")),
        sa.UniqueConstraint("team_id", "round_id", name=op.f("uq_round_rebuild_team_id_round_id")),
    )


def downgrade() -> None:
    op.drop_table("round_rebuild")
    op.drop_column("team", "rebuild_choices")
