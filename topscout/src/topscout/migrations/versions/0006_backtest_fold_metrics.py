"""backtest folds keep their own metrics

Expand only: a nullable backtest_fold.metrics (slice 4: each fold's realized points,
hindsight optimum and picks, so a gate result can be audited fold by fold).

Revision ID: 0006
Revises: 0005
Created: 2026-09-23 21:40:00
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "backtest_fold",
        sa.Column("metrics", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("backtest_fold", "metrics")
