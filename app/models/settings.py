from sqlalchemy import BigInteger, Column, String, Integer, Boolean, JSON, Text
from app.core.database import Base
from app.models.user import user_fk


class AppSettings(Base):
    """One row per user (legacy row id='main' belongs to the first registered user)."""
    __tablename__ = "app_settings"

    id = Column(String, primary_key=True)
    user_id = user_fk(unique=True)
    theme = Column(String, default="auto")          # auto|light|dark
    # Security
    pw_hash = Column(String, default="")
    pattern_hash = Column(String, default="")
    salt = Column(String, default="")
    recovery_hash = Column(String, default="")
    app_lock = Column(Boolean, default=False)
    finger = Column(Boolean, default=True)
    face = Column(Boolean, default=True)
    fails = Column(Integer, default=0)
    locked_until = Column(BigInteger, default=0)    # epoch ms (BIGINT: ms overflow INTEGER)
    # Recovery key rotation (prepare -> commit)
    pending_recovery_hash = Column(String, nullable=True)
    pending_recovery_id = Column(String, nullable=True)
    # Biometric unlock: Argon2id hash of a random device secret
    bio_hash = Column(String, nullable=True)
    # HIS-18 envelope encryption material (base64; server never sees the DEK)
    kdf_iter = Column(Integer, nullable=True)
    salt_pw = Column(Text, nullable=True)
    wrapped_dek_pw = Column(Text, nullable=True)
    salt_rk = Column(Text, nullable=True)
    wrapped_dek_rk = Column(Text, nullable=True)
    # Reminders
    rem_count = Column(Integer, default=10)
    rem_start = Column(String, default="21:00")
    rem_gap = Column(Integer, default=15)
    rem_morning = Column(String, default="09:00")   # HIS-57: reminder after a Pending day
    rem_tone = Column(String, default="")          # HIS-60: phone tone URI; "" = default alarm
    rem_tone_name = Column(String, default="Default alarm")
    rem_perms = Column(JSON, default=lambda: {"notif": True, "exact": True, "dnd": False, "battery": False})
    # Backup
    backup_auto = Column(Boolean, default=True)
    backup_last_at = Column(String, nullable=True)
    backup_last_kind = Column(String, nullable=True)
    # App state
    onboarded = Column(Boolean, default=False)
    phone_face = Column(Boolean, default=True)
    morning_pending = Column(String, nullable=True)  # date string
    # Day tracking: JSON dict {date -> "done"|"none"|"pending"}
    days = Column(JSON, default=dict)
    # Last category choice: JSON dict {catId -> itemName}
    last_choice = Column(JSON, default=dict)
