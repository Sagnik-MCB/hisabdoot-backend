"""Subscriptions: free first month, then a Google Play plan.

13 Dec 2026: users.trial_ends_at (TIMESTAMPTZ, NULL) and table subscriptions (one row per
Play purchase token). Users that exist before this migration get 30 days from now, so nobody
is locked out on the day it is deployed.
Works on Postgres and SQLite.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-13
"""
from datetime import datetime, timedelta, timezone
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: Union[str, None] = "0010"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("trial_ends_at", sa.DateTime(timezone=True), nullable=True))
    users = sa.table("users", sa.column("trial_ends_at", sa.DateTime(timezone=True)))
    op.execute(users.update().values(trial_ends_at=datetime.now(timezone.utc) + timedelta(days=30)))
    op.create_table(
        "subscriptions",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("product_id", sa.String(), nullable=False),
        sa.Column("purchase_token", sa.String(), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("auto_renewing", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("acknowledged", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("purchase_token", name="uq_subscriptions_purchase_token"),
    )
    op.create_index("ix_subscriptions_user_id", "subscriptions", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_subscriptions_user_id", table_name="subscriptions")
    op.drop_table("subscriptions")
    op.drop_column("users", "trial_ends_at")
