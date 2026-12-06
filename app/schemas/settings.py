import base64
import re
from typing import Dict, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

APP_PASSWORD_MIN = 6
PATTERN_RE = re.compile(r"^[1-9]{4,9}$")


def validate_pattern(v: Optional[str]) -> Optional[str]:
    """Pattern = digit string of dots 1-9, unique digits, length >= 4."""
    if v is None:
        return v
    if not PATTERN_RE.match(v) or len(set(v)) != len(v):
        raise ValueError("pattern must be at least 4 unique dots (digits 1-9)")
    return v


HHMM_RE = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
DAY_STATES = ("done", "none", "pending")


def _hhmm(v: Optional[str]) -> Optional[str]:
    if v is not None and not HHMM_RE.match(v):
        raise ValueError("time must be HH:MM")
    return v


class RemindersUpdate(BaseModel):
    """HIS-51/52/57/60. rem_count below 10 is refused in the endpoint (422 min_reminders)."""
    model_config = ConfigDict(extra="forbid")
    rem_count: Optional[int] = Field(default=None, le=30)
    rem_start: Optional[str] = None
    rem_gap: Optional[int] = Field(default=None, ge=5, le=60)
    rem_morning: Optional[str] = None
    rem_tone: Optional[str] = Field(default=None, max_length=500)       # content:// URI or ""
    rem_tone_name: Optional[str] = Field(default=None, max_length=100)
    rem_perms: Optional[Dict[str, bool]] = None
    _t = field_validator("rem_start", "rem_morning")(classmethod(lambda cls, v: _hhmm(v)))


class PendingDayOut(BaseModel):
    date: str
    count: int          # visible entries on that date (hidden ones count nowhere)


class SecurityUpdate(BaseModel):
    """Only these flags; hashes can no longer be written directly (HIS-16)."""
    model_config = ConfigDict(extra="forbid")
    app_lock: Optional[bool] = None
    finger: Optional[bool] = None
    face: Optional[bool] = None


class OnboardIn(BaseModel):
    password: str = Field(min_length=APP_PASSWORD_MIN, max_length=256)
    pattern: Optional[str] = None
    _p = field_validator("pattern")(classmethod(lambda cls, v: validate_pattern(v)))


class UnlockIn(BaseModel):
    method: Literal["password", "pattern", "bio"] = "password"
    credential: str = Field(min_length=1, max_length=512)


class ChangePasswordIn(BaseModel):
    current_password: str = Field(max_length=256)
    new_password: str = Field(min_length=APP_PASSWORD_MIN, max_length=256)


class SetPatternIn(BaseModel):
    pattern: Optional[str] = None
    _p = field_validator("pattern")(classmethod(lambda cls, v: validate_pattern(v)))


class ResetPasswordIn(BaseModel):
    recovery_key: str = Field(min_length=1, max_length=64)
    new_password: str = Field(min_length=APP_PASSWORD_MIN, max_length=256)


class RecoveryCommitIn(BaseModel):
    prepare_id: str


class BioIn(BaseModel):
    secret: str = Field(min_length=16, max_length=512)


def _b64(v: Optional[str]) -> Optional[str]:
    if v is None:
        return v
    try:
        base64.b64decode(v, validate=True)
    except Exception:
        raise ValueError("must be base64")
    return v


class KeysIn(BaseModel):
    kdf_iter: Optional[int] = Field(None, ge=100_000, le=10_000_000)
    salt_pw: Optional[str] = Field(None, max_length=4096)
    wrapped_dek_pw: Optional[str] = Field(None, max_length=4096)
    salt_rk: Optional[str] = Field(None, max_length=4096)
    wrapped_dek_rk: Optional[str] = Field(None, max_length=4096)

    _b = field_validator("salt_pw", "wrapped_dek_pw", "salt_rk", "wrapped_dek_rk")(
        classmethod(lambda cls, v: _b64(v)))


class KeysOut(BaseModel):
    kdf_iter: Optional[int] = None
    salt_pw: Optional[str] = None
    wrapped_dek_pw: Optional[str] = None
    salt_rk: Optional[str] = None
    wrapped_dek_rk: Optional[str] = None


class SettingsOut(BaseModel):
    theme: str
    app_lock: bool
    finger: bool
    face: bool
    rem_count: int
    rem_start: str
    rem_gap: int
    rem_morning: str = "09:00"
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
    has_recovery: bool = False
    bio_enabled: bool = False
    has_keys: bool = False
    fails: int = 0
    locked_until: int = 0   # epoch ms; > now means unlock is blocked

    class Config:
        from_attributes = True


class OnboardOut(SettingsOut):
    unlock_token: str
