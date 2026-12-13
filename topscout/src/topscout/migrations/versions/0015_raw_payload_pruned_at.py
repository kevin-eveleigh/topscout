"""news page retention

Expand only: raw_payload.pruned_at, set when retention empties an old news page's body.

Revision ID: 0015
Revises: 0014
Created: 2026-12-09 13:30:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("raw_payload", sa.Column("pruned_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("raw_payload", "pruned_at")
