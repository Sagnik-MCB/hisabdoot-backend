from pydantic import BaseModel
from typing import Optional


class UnlockRequest(BaseModel):
    password: Optional[str] = None
    pattern: Optional[str] = None  # digit string e.g. "03678"
    recovery_key: Optional[str] = None
    new_password: Optional[str] = None  # used with recovery_key to reset


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    unlocked: bool = True


class SetupRequest(BaseModel):
    password: str
    pattern: Optional[str] = None


class OnboardRequest(BaseModel):
    password: str
    pattern: Optional[str] = None
    account_balances: dict  # {accountId: amount_rupees}
