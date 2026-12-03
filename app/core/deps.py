from typing import Optional

from fastapi import Depends, Header
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import ApiError
from app.core.security import TokenExpired, decode_token
from app.models.user import User

_bearer = HTTPBearer(auto_error=False)


def _unauth(code: str) -> ApiError:
    return ApiError(401, code, headers={"WWW-Authenticate": "Bearer"})


def get_current_user(creds: Optional[HTTPAuthorizationCredentials] = Depends(_bearer),
                     db: Session = Depends(get_db)) -> User:
    if not creds or creds.scheme.lower() != "bearer" or not creds.credentials:
        raise _unauth("not_authenticated")
    try:
        data = decode_token(creds.credentials, "access")
    except TokenExpired:
        raise _unauth("token_expired")
    if not data or not data.get("sub"):
        raise _unauth("not_authenticated")
    user = db.get(User, data["sub"])
    if not user or int(data.get("tv", 0)) != (user.token_version or 0):
        raise _unauth("not_authenticated")
    return user


def unlock_state(x_unlock: Optional[str] = Header(None, alias="X-Unlock"),
                 user: User = Depends(get_current_user)) -> bool:
    """True when the request carries a valid unlock token for the current user."""
    if not x_unlock:
        return False
    try:
        data = decode_token(x_unlock, "unlock")
    except TokenExpired:
        return False
    return bool(data and data.get("sub") == user.id)


def require_unlocked(unlocked: bool = Depends(unlock_state)) -> None:
    if not unlocked:
        raise ApiError(403, "unlock_required")


def ensure_unlocked(unlocked: bool) -> None:
    if not unlocked:
        raise ApiError(403, "unlock_required")
