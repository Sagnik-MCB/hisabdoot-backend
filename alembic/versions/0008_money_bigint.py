"""Money columns to BIGINT.

Break testing 09 Dec 2026: every paise column was INTEGER (32-bit, at most 2,147,483,647 paise,
about ₹2.15 crore) on Postgres, while the app allows ₹10 crore per entry and more in an account.
A bigger amount failed with "integer out of range" (500). BIGINT holds any amount the app allows.

Postgres: ALTER COLUMN ... TYPE BIGINT (widening; existing values are kept, nothing is lost).
SQLite (local only): integers are already 64-bit, so nothing to do.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-09
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: Union[str, None] = "0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (table, column, nullable)
MONEY = [
    ("transactions", "amt", False),
    ("recurring_entries", "amt", False),
    ("accounts", "opening", False),
    ("monthly_plans", "M", False),
    ("monthly_plans", "M0", True),
    ("monthly_plans", "closed_start_es", True),
    ("monthly_plans", "closed_end_es", True),
    ("monthly_plans", "closed_estimates", True),
    ("monthly_plans", "closed_actual", True),
    ("plan_items", "E", False),
    ("plan_items", "plan_e", True),
    ("plan_changes", "amt", False),
    ("plan_changes", "after", False),
    ("exceeded_records", "over", False),
    ("exceeded_records", "before", False),
    ("exceeded_records", "after", False),
]


def _alter(to_type, from_type) -> None:
    if op.get_bind().dialect.name == "sqlite":
        return
    for table, col, nullable in MONEY:
        op.alter_column(table, col, type_=to_type, existing_type=from_type, existing_nullable=nullable)


def upgrade() -> None:
    _alter(sa.BigInteger(), sa.Integer())


def downgrade() -> None:
    # Fails (and changes nothing) if a value no longer fits in INTEGER.
    _alter(sa.Integer(), sa.BigInteger())
