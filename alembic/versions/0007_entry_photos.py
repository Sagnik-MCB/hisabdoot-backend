"""HIS-79 bill photos (entry_photos) and HIS-97 indexes on transactions.

Plain CREATE TABLE / CREATE INDEX only, so it runs on Postgres (live) and SQLite (local).
transactions.enc_photo stays (unused) so old undo-trash rows and backups still load.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-06
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: Union[str, None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "entry_photos",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("txn_id", sa.String(), nullable=False),
        sa.Column("mime", sa.String(), nullable=False, server_default="image/jpeg"),
        sa.Column("data", sa.Text(), nullable=False),
        sa.Column("enc", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.String(), nullable=False),
    )
    op.create_index("ix_entry_photos_user_id", "entry_photos", ["user_id"])
    op.create_index("ix_entry_photos_txn_id", "entry_photos", ["txn_id"], unique=True)
    op.create_index("ix_transactions_user_date", "transactions", ["user_id", "date"])
    op.create_index("ix_transactions_user_item_date", "transactions", ["user_id", "item_id", "date"])


def downgrade() -> None:
    op.drop_index("ix_transactions_user_item_date", table_name="transactions")
    op.drop_index("ix_transactions_user_date", table_name="transactions")
    op.drop_index("ix_entry_photos_txn_id", table_name="entry_photos")
    op.drop_index("ix_entry_photos_user_id", table_name="entry_photos")
    op.drop_table("entry_photos")
