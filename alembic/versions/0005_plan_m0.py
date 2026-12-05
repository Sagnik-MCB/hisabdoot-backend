"""HIS-30 / HIS-35: monthly_plans.M0 keeps the money in hand saved with the plan.

A later correction of M becomes a pending saving change instead of moving the approved
saving silently. Add a nullable column and copy M into it: runs on Postgres (live) and
SQLite (local).

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-05
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: Union[str, None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("monthly_plans", sa.Column("M0", sa.Integer(), nullable=True))
    op.execute('UPDATE monthly_plans SET "M0" = "M"')


def downgrade() -> None:
    with op.batch_alter_table("monthly_plans") as batch:
        batch.drop_column("M0")
