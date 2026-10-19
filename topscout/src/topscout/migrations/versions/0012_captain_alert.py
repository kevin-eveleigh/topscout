"""captain alert

Expand only: notification_pref.captain, on by default (whether your captain starts,
from the confirmed lineup of his match).

Revision ID: 0012
Revises: 0011
Created: 2026-10-19 14:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "notification_pref",
        sa.Column("captain", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("notification_pref", "captain")
