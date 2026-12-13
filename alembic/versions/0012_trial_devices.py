"""One free month per phone.

13 Dec 2026: table trial_devices (HMAC of the phone's Android ID → first account seen on
it). A new account on a phone that already gave a free month starts with it ended.
Existing users keep their trial_ends_at. Works on Postgres and SQLite.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-13
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: Union[str, None] = "0011"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "trial_devices",
        sa.Column("device_hash", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("trial_devices")
