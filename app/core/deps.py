from typing import Optional

from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import ApiError
from app.core.security import TokenExpired, decode_token, password_key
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


def _unlock_data(x_unlock: Optional[str], user: User, db: Session) -> Optional[dict]:
    """The unlock token's claims when it is valid for this user and the current app password."""
    if not x_unlock:
        return None
    try:
        data = decode_token(x_unlock, "unlock")
    except TokenExpired:
        return None
    if not data or data.get("sub") != user.id:
        return None
    from app.models.settings import AppSettings
    s = db.query(AppSettings).filter(AppSettings.user_id == user.id).first()
    if data.get("pk") != password_key(s.pw_hash if s else ""):
        return None   # made before a password change or reset
    return data


def unlock_state(x_unlock: Optional[str] = Header(None, alias="X-Unlock"),
                 user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> bool:
    """True when the request carries a valid unlock token for the current user."""
    return _unlock_data(x_unlock, user, db) is not None


def unlock_method(x_unlock: Optional[str] = Header(None, alias="X-Unlock"),
                  user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Optional[str]:
    """How the current unlock was made: password | pattern | bio, or None when not unlocked."""
    data = _unlock_data(x_unlock, user, db)
    return (data.get("m") or "password") if data else None


def ensure_strong_unlock(method: Optional[str]) -> None:
    """HIS-48 (decision 06 Dec 2026): unhiding and lock settings need the password or biometric.
    A pattern unlock only reveals hidden data."""
    if method is None:
        raise ApiError(403, "unlock_required")
    if method == "pattern":
        raise ApiError(403, "password_required")


def require_strong_unlock(method: Optional[str] = Depends(unlock_method)) -> None:
    ensure_strong_unlock(method)


def require_unlocked(unlocked: bool = Depends(unlock_state)) -> None:
    if not unlocked:
        raise ApiError(403, "unlock_required")


def ensure_unlocked(unlocked: bool) -> None:
    if not unlocked:
        raise ApiError(403, "unlock_required")


def parse_reveal(x_reveal: Optional[str]):
    """X-Reveal (13 Dec 2026): "all" or absent = every hidden thing; otherwise a comma list
    of i:<item id> and t:<entry id>, the hidden items and entries the user picked to show."""
    v = (x_reveal or "").strip()
    if not v or v == "all":
        return None
    items, txns = set(), set()
    for part in v.split(",")[:2000]:
        part = part.strip()
        if part.startswith("i:") and len(part) > 2:
            items.add(part[2:])
        elif part.startswith("t:") and len(part) > 2:
            txns.add(part[2:])
    return (frozenset(items), frozenset(txns))


def reveal_hidden(request: Request, x_unlock: Optional[str] = Header(None, alias="X-Unlock"),
                  x_reveal: Optional[str] = Header(None, alias="X-Reveal"),
                  user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> None:
    """Decision 07 Dec 2026: while hidden data is shown (the app sends X-Unlock only then),
    reads work every figure out as if nothing was ever hidden. Writes never do, so saved
    records (alerts, approved changes, closed months) stay as they are. 13 Dec 2026: only
    what X-Reveal names counts as shown."""
    from app.services.calc import REVEAL_KEY, SEL_KEY
    db.info[SEL_KEY] = parse_reveal(x_reveal)   # also read by a report that includes hidden
    if request.method != "GET" and not request.url.path.endswith("/transactions/preview"):
        return
    if unlock_state(x_unlock, user, db):
        db.info[REVEAL_KEY] = True


def require_active_subscription(user: User = Depends(get_current_user),
                                db: Session = Depends(get_db)) -> None:
    """13 Dec 2026: after the free first month every data route needs an active plan."""
    from app.services.billing import has_access
    if not has_access(db, user):
        raise ApiError(402, "subscription_required")
