"""golden subs used and telegram prompt

Expand only: nullable team.golden_subs_used and team.golden_subs_used_round (how many
golden subs the user says they used, and a round of the half they said it in), and
app_user.telegram_prompt_dismissed_at.

Revision ID: 0009
Revises: 0008
Created: 2026-10-11 12:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "app_user",
        sa.Column("telegram_prompt_dismissed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("team", sa.Column("golden_subs_used", sa.SmallInteger(), nullable=True))
    op.add_column("team", sa.Column("golden_subs_used_round", sa.SmallInteger(), nullable=True))


def downgrade() -> None:
    op.drop_column("team", "golden_subs_used_round")
    op.drop_column("team", "golden_subs_used")
    op.drop_column("app_user", "telegram_prompt_dismissed_at")
