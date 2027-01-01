from typing import Literal, Optional

from pydantic import BaseModel, EmailStr, Field, field_validator


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=256)
    # Phone's Android ID: one free month per phone (services/billing.claim_trial)
    device_id: Optional[str] = Field(default=None, max_length=128)

    @field_validator("email")
    @classmethod
    def _lower(cls, v: str) -> str:
        return v.strip().lower()


class LoginIn(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=256)
    device_id: Optional[str] = Field(default=None, max_length=128)

    @field_validator("email")
    @classmethod
    def _lower(cls, v: str) -> str:
        return v.strip().lower()


class ResetPasswordIn(BaseModel):
    """2 Jan 2027: forgot password. The user proves the account with the app password or
    the recovery key set in the app (no email is sent)."""
    email: str = Field(max_length=320)
    method: Literal["password", "recovery"]
    credential: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=8, max_length=256)
    device_id: Optional[str] = Field(default=None, max_length=128)

    @field_validator("email")
    @classmethod
    def _lower(cls, v: str) -> str:
        return v.strip().lower()


class RefreshIn(BaseModel):
    refresh_token: str


class UserOut(BaseModel):
    id: str
    email: str


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


class AuthOut(TokenPair):
    user: UserOut
