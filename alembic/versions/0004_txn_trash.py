"""HIS-26: transaction_trash table for Undo of a deleted entry.

Plain CREATE TABLE / CREATE INDEX only, so it runs on Postgres (live) and SQLite (local).

Revision ID: 0004
Revises: 0002
Create Date: 2026-12-05
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: Union[str, None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "transaction_trash",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("deleted_at", sa.String(), nullable=False),
    )
    op.create_index("ix_transaction_trash_user_id", "transaction_trash", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_transaction_trash_user_id", table_name="transaction_trash")
    op.drop_table("transaction_trash")
