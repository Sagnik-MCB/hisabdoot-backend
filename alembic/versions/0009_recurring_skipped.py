"""Recurring entries: due dates waiting for their month's plan.

2nd break test 09 Dec 2026: a recurring entry whose start month had no plan stopped every later
entry for good. Such past dates are now kept in `skipped` and posted once that month's plan is
saved, while later months are posted as usual.

Adds recurring_entries.skipped (VARCHAR, NOT NULL, default ''); existing rows get ''.
Works on Postgres and SQLite.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-09
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: Union[str, None] = "0008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("recurring_entries",
                  sa.Column("skipped", sa.String(), nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("recurring_entries", "skipped")
