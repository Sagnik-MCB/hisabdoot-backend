"""Baseline: schema exactly as it was created by Base.metadata.create_all() before Sprint 1.

Live (Railway) DB already has these tables -> run `alembic stamp 0001` there.
As an extra safety net every create is skipped when the table already exists, so an
accidental `alembic upgrade head` on the live DB does not fail or touch data.

Revision ID: 0001
Revises:
Create Date: 2026-12-03
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _create(name, *cols):
    if not sa.inspect(op.get_bind()).has_table(name):
        op.create_table(name, *cols)


def upgrade() -> None:
    _create("accounts",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("name", sa.String(), nullable=False),
            sa.Column("type", sa.String(), nullable=False),
            sa.Column("opening", sa.Integer(), nullable=False),
            sa.Column("sort_order", sa.Integer()),
            sa.Column("active", sa.Boolean()))
    _create("categories",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("name", sa.String(), nullable=False),
            sa.Column("icon", sa.String(), nullable=False),
            sa.Column("kind", sa.String(), nullable=False),
            sa.Column("sort_order", sa.Integer()))
    _create("subcategories",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("category_id", sa.String(), sa.ForeignKey("categories.id"), nullable=False),
            sa.Column("name", sa.String(), nullable=False),
            sa.Column("icon", sa.String(), nullable=False),
            sa.Column("sort_order", sa.Integer()))
    _create("contacts",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("name", sa.String(), nullable=False),
            sa.Column("phone", sa.String(), nullable=False))
    _create("share_history",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("contact_id", sa.String(), sa.ForeignKey("contacts.id"), nullable=False),
            sa.Column("date", sa.String(), nullable=False),
            sa.Column("period", sa.String(), nullable=False),
            sa.Column("pages", sa.Integer()))
    _create("monthly_plans",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("month_key", sa.String(), nullable=False),
            sa.Column("M", sa.Integer(), nullable=False),
            sa.Column("saved_at", sa.String(), nullable=False),
            sa.Column("closed_date", sa.String()),
            sa.Column("closed_start_es", sa.Integer()),
            sa.Column("closed_end_es", sa.Integer()),
            sa.Column("closed_estimates", sa.Integer()),
            sa.Column("closed_actual", sa.Integer()),
            # same name Postgres generates for create_all()'s unique=True
            sa.UniqueConstraint("month_key", name="monthly_plans_month_key_key"))
    _create("plan_items",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("plan_id", sa.String(), sa.ForeignKey("monthly_plans.id"), nullable=False),
            sa.Column("name", sa.String(), nullable=False),
            sa.Column("E", sa.Integer(), nullable=False),
            sa.Column("plan_e", sa.Integer()),
            sa.Column("type", sa.String(), nullable=False),
            sa.Column("due", sa.Integer()),
            sa.Column("done", sa.Boolean()),
            sa.Column("done_date", sa.String()),
            sa.Column("hidden", sa.Boolean()),
            sa.Column("removed", sa.Boolean()),
            sa.Column("sort_order", sa.Integer()),
            sa.Column("alerted", sa.JSON()))
    _create("plan_changes",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("plan_id", sa.String(), sa.ForeignKey("monthly_plans.id"), nullable=False),
            sa.Column("key", sa.String(), nullable=False),
            sa.Column("amt", sa.Integer(), nullable=False),
            sa.Column("cause", sa.String(), nullable=False),
            sa.Column("item_name", sa.String()),
            sa.Column("hidden", sa.Boolean()),
            sa.Column("date", sa.String(), nullable=False),
            sa.Column("approved_at", sa.String(), nullable=False),
            sa.Column("after", sa.Integer(), nullable=False))
    _create("exceeded_records",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("plan_id", sa.String(), sa.ForeignKey("monthly_plans.id"), nullable=False),
            sa.Column("item_id", sa.String(), nullable=False),
            sa.Column("name", sa.String(), nullable=False),
            sa.Column("date", sa.String(), nullable=False),
            sa.Column("over", sa.Integer(), nullable=False),
            sa.Column("before", sa.Integer(), nullable=False),
            sa.Column("after", sa.Integer(), nullable=False),
            sa.Column("hidden", sa.Boolean()))
    _create("alerts",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("plan_id", sa.String(), sa.ForeignKey("monthly_plans.id"), nullable=False),
            sa.Column("item_id", sa.String(), nullable=False),
            sa.Column("level", sa.String(), nullable=False),
            sa.Column("date", sa.String(), nullable=False),
            sa.Column("read", sa.Boolean()))
    _create("recurring_entries",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("type", sa.String(), nullable=False),
            sa.Column("name", sa.String(), nullable=False),
            sa.Column("amt", sa.Integer(), nullable=False),
            sa.Column("freq", sa.String(), nullable=False),
            sa.Column("start", sa.String(), nullable=False),
            sa.Column("last", sa.String()),
            sa.Column("cat", sa.String(), sa.ForeignKey("categories.id"), nullable=False),
            sa.Column("acc", sa.String(), sa.ForeignKey("accounts.id"), nullable=False),
            sa.Column("item_name", sa.String()),
            sa.Column("hidden", sa.Boolean()),
            sa.Column("active", sa.Boolean()))
    _create("transactions",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("type", sa.String(), nullable=False),
            sa.Column("amt", sa.Integer(), nullable=False),
            sa.Column("date", sa.String(), nullable=False),
            sa.Column("time", sa.String(), nullable=False),
            sa.Column("cat", sa.String(), sa.ForeignKey("categories.id")),
            sa.Column("sub", sa.String(), sa.ForeignKey("subcategories.id")),
            sa.Column("acc", sa.String(), sa.ForeignKey("accounts.id"), nullable=False),
            sa.Column("to_acc", sa.String(), sa.ForeignKey("accounts.id")),
            sa.Column("item_id", sa.String(), sa.ForeignKey("plan_items.id")),
            sa.Column("note", sa.String()),
            sa.Column("tags", sa.JSON()),
            sa.Column("hidden", sa.Boolean()),
            sa.Column("oneoff", sa.Boolean()),
            sa.Column("pre_plan", sa.Boolean()),
            sa.Column("rec_id", sa.String(), sa.ForeignKey("recurring_entries.id")))
    _create("app_settings",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("theme", sa.String()),
            sa.Column("pw_hash", sa.String()),
            sa.Column("pattern_hash", sa.String()),
            sa.Column("salt", sa.String()),
            sa.Column("recovery_hash", sa.String()),
            sa.Column("app_lock", sa.Boolean()),
            sa.Column("finger", sa.Boolean()),
            sa.Column("face", sa.Boolean()),
            sa.Column("fails", sa.Integer()),
            sa.Column("locked_until", sa.Integer()),
            sa.Column("rem_count", sa.Integer()),
            sa.Column("rem_start", sa.String()),
            sa.Column("rem_gap", sa.Integer()),
            sa.Column("rem_tone", sa.String()),
            sa.Column("rem_tone_name", sa.String()),
            sa.Column("rem_perms", sa.JSON()),
            sa.Column("backup_auto", sa.Boolean()),
            sa.Column("backup_last_at", sa.String()),
            sa.Column("backup_last_kind", sa.String()),
            sa.Column("onboarded", sa.Boolean()),
            sa.Column("phone_face", sa.Boolean()),
            sa.Column("morning_pending", sa.String()),
            sa.Column("days", sa.JSON()),
            sa.Column("last_choice", sa.JSON()))


def downgrade() -> None:
    for t in ["transactions", "recurring_entries", "alerts", "exceeded_records", "plan_changes",
              "plan_items", "monthly_plans", "share_history", "contacts", "subcategories",
              "categories", "accounts", "app_settings"]:
        op.drop_table(t)
