"""email reminders

Expand only: notification_pref.email, off by default (reminders by email next to
Telegram).

Revision ID: 0010
Revises: 0009
Created: 2026-10-11 16:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "notification_pref",
        sa.Column("email", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("notification_pref", "email")
