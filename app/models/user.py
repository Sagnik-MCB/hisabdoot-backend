from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, func

from app.core.database import Base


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
