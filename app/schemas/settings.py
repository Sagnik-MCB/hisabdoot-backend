from pydantic import BaseModel
from typing import Optional, Dict


class RemindersUpdate(BaseModel):
    rem_count: Optional[int] = None
    rem_start: Optional[str] = None
    rem_gap: Optional[int] = None
    rem_tone: Optional[str] = None
    rem_tone_name: Optional[str] = None
    rem_perms: Optional[Dict[str, bool]] = None


class SecurityUpdate(BaseModel):
    pw_hash: Optional[str] = None
    pattern_hash: Optional[str] = None
    salt: Optional[str] = None
    recovery_hash: Optional[str] = None
    app_lock: Optional[bool] = None
    finger: Optional[bool] = None
    face: Optional[bool] = None


class SettingsOut(BaseModel):
    theme: str
    app_lock: bool
    finger: bool
    face: bool
    rem_count: int
    rem_start: str
    rem_gap: int
    rem_tone: str
    rem_tone_name: str
    rem_perms: Dict[str, bool]
    backup_auto: bool
    backup_last_at: Optional[str]
    backup_last_kind: Optional[str]
    onboarded: bool
    phone_face: bool
    morning_pending: Optional[str]
    days: Dict[str, str]
    last_choice: Dict[str, str]
    has_password: bool
    has_pattern: bool

    class Config:
        from_attributes = True
