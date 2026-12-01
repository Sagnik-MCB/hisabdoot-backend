from sqlalchemy import Column, String, Integer, Boolean, JSON
from app.core.database import Base


class AppSettings(Base):
    """Single-row table (id='main') for all app settings."""
    __tablename__ = "app_settings"

    id = Column(String, primary_key=True, default="main")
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
    locked_until = Column(Integer, default=0)       # epoch ms
    # Reminders
    rem_count = Column(Integer, default=10)
    rem_start = Column(String, default="21:00")
    rem_gap = Column(Integer, default=15)
    rem_tone = Column(String, default="radar")
    rem_tone_name = Column(String, default="Radar")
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
