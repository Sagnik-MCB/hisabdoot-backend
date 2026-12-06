"""HIS-57: app_settings.rem_morning, the time of the reminder after a Pending day.

Decision 06 Dec 2026: 09:00, editable. Plain ADD COLUMN with a server default: runs on
Postgres (live) and SQLite (local).

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-06
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: Union[str, None] = "0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("app_settings", sa.Column("rem_morning", sa.String(), nullable=True,
                                            server_default="09:00"))


def downgrade() -> None:
    with op.batch_alter_table("app_settings") as batch:
        batch.drop_column("rem_morning")
