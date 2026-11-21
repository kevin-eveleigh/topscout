"""advice-changed alert

Expand only: notification_pref.advice_changes, on by default (the advice you were sent
changed before the deadline).

Revision ID: 0014
Revises: 0013
Created: 2026-11-21 15:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "notification_pref",
        sa.Column("advice_changes", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("notification_pref", "advice_changes")
