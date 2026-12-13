from datetime import datetime, timedelta, timezone

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, UniqueConstraint, func

from app.core.database import Base


TRIAL_DAYS = 30


def _now() -> datetime:
    return datetime.now(timezone.utc)


def user_fk(unique: bool = False) -> Column:
    """Owner column used by every per-user table.

    Nullable until migration 0003_user_not_null is applied (after the legacy claim)."""
    return Column(String, ForeignKey("users.id", ondelete="CASCADE"),
                  nullable=True, index=True, unique=unique)


class User(Base):
    __tablename__ = "users"

    id = Column(String, primary_key=True)
    email = Column(String, nullable=False, unique=True)
    password_hash = Column(String, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    token_version = Column(Integer, nullable=False, default=0, server_default="0")
    # Subscription (13 Dec 2026): the free first month ends here; after it the app needs an
    # active Google Play subscription. Set at registration; existing users got 30 days from
    # the deploy (migration 0011).
    trial_ends_at = Column(DateTime(timezone=True), nullable=True,
                           default=lambda: _now() + timedelta(days=TRIAL_DAYS))


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id = Column(String, primary_key=True)
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash = Column(String, nullable=False, unique=True)
    family_id = Column(String, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    revoked = Column(Boolean, nullable=False, default=False, server_default="false")
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class LoginAttempt(Base):
    """Failed login tracking per email+IP (5 fails -> 15 min block)."""
    __tablename__ = "login_attempts"

    key = Column(String, primary_key=True)          # "<email>|<ip>"
    fails = Column(Integer, nullable=False, default=0, server_default="0")
    first_at = Column(DateTime(timezone=True), nullable=True)
    locked_until = Column(DateTime(timezone=True), nullable=True)


class Subscription(Base):
    """A Google Play subscription purchase, checked with the Play Developer API (13 Dec 2026).
    Not part of backups: a restore never brings back or removes a paid plan."""
    __tablename__ = "subscriptions"
    __table_args__ = (UniqueConstraint("purchase_token", name="uq_subscriptions_purchase_token"),)

    id = Column(String, primary_key=True)
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    product_id = Column(String, nullable=False)
    purchase_token = Column(String, nullable=False)
    state = Column(String, nullable=False)              # Play subscriptionState
    expires_at = Column(DateTime(timezone=True), nullable=True)
    auto_renewing = Column(Boolean, nullable=False, default=False, server_default="false")
    acknowledged = Column(Boolean, nullable=False, default=False, server_default="false")
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(),
                        default=_now, onupdate=_now)
