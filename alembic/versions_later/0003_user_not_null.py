"""user_id NOT NULL on every per-user table.

DEPLOY LATER: this file lives in alembic/versions_later/ so that the automatic
`alembic upgrade head` on start does NOT run it. Apply it only after the first user has
registered on live and claimed the legacy rows:

    git mv alembic/versions_later/0003_user_not_null.py alembic/versions/
    (deploy) -> start command runs `alembic upgrade head`

It refuses to run (and changes nothing) while any row still has user_id NULL.

Revision ID: 0003
Revises: 0008
Create Date: 2026-12-03
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: Union[str, None] = "0009"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = [
    "accounts", "categories", "subcategories", "transactions", "monthly_plans", "plan_items",
    "plan_changes", "exceeded_records", "alerts", "recurring_entries", "contacts", "share_history",
    "app_settings",
]


def upgrade() -> None:
    bind = op.get_bind()
    bad = {}
    for t in TABLES:
        n = bind.execute(sa.text(f"SELECT count(*) FROM {t} WHERE user_id IS NULL")).scalar()
        if n:
            bad[t] = n
    if bad:
        raise RuntimeError(
            "0003_user_not_null: rows without an owner remain (register the first user to claim "
            f"legacy data first): {bad}")
    for t in TABLES:
        op.alter_column(t, "user_id", existing_type=sa.String(), nullable=False)


def downgrade() -> None:
    for t in TABLES:
        op.alter_column(t, "user_id", existing_type=sa.String(), nullable=True)
