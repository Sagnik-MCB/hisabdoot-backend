"""Share history: when each share was started.

Checklist run 10 Dec 2026: shares made on the same day were listed in no set order, so the
newest was not always first (CT-06). Adds share_history.created_at (VARCHAR, NULL, ISO UTC
datetime); existing rows stay NULL and sort by their date only.
Works on Postgres and SQLite.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-10
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: Union[str, None] = "0009"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("share_history", sa.Column("created_at", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("share_history", "created_at")
