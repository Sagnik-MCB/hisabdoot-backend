from datetime import timedelta

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.deps import get_current_user
from app.core.errors import ApiError
from app.core.security import (create_access_token, dummy_verify, hash_password,
                               hash_refresh_token, new_id, new_refresh_token, utcnow,
                               verify_secret)
from app.models.user import LoginAttempt, RefreshToken, User
from app.schemas.auth import AuthOut, LoginIn, RefreshIn, RegisterIn, ResetPasswordIn, TokenPair, UserOut
from app.services import billing
from app.services.seed import claim_legacy, ensure_settings, lock_registration, seed_user_defaults

router = APIRouter(prefix="/auth", tags=["auth"])


def _client_ip(request: Request) -> str:
    # Behind Railway's proxy the right-most X-Forwarded-For entry is the one the proxy added.
    xff = request.headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"


def _issue_refresh(db: Session, user: User, family_id: str = None) -> str:
    token = new_refresh_token()
    db.add(RefreshToken(id=new_id(), user_id=user.id, token_hash=hash_refresh_token(token),
                        family_id=family_id or new_id(),
                        expires_at=utcnow() + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
                        revoked=False))
    return token


def _auth_out(db: Session, user: User) -> AuthOut:
    refresh = _issue_refresh(db, user)
    db.commit()
    return AuthOut(access_token=create_access_token(user.id, user.token_version or 0),
                   refresh_token=refresh, expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
                   user=UserOut(id=user.id, email=user.email))


@router.post("/register", response_model=AuthOut, status_code=201)
def register(body: RegisterIn, db: Session = Depends(get_db)):
    lock_registration(db)  # transaction-scoped advisory lock: one registration at a time
    if db.query(User).filter(User.email == body.email).first():
        db.rollback()
        raise ApiError(409, "email_taken")
    first_user = db.query(User).count() == 0
    user = User(id=new_id(), email=body.email, password_hash=hash_password(body.password),
                token_version=0)
    db.add(user)
    db.flush()
    if first_user:
        # Decision 3: legacy (pre multi-user) data belongs to the first registered user.
        counts = claim_legacy(db, user.id)
        if not counts.get("categories") and not counts.get("accounts"):
            seed_user_defaults(db, user.id)  # fresh database: nothing to claim
        ensure_settings(db, user.id)
    else:
        seed_user_defaults(db, user.id)
    billing.claim_trial(db, user, body.device_id)
    try:
        return _auth_out(db, user)
    except IntegrityError:
        db.rollback()
        raise ApiError(409, "email_taken")


def _check_attempts(db: Session, key: str):
    """The attempt row for `key` (email|ip), or 429 while it is locked."""
    now = utcnow()
    att = db.get(LoginAttempt, key)
    if att and att.locked_until and att.locked_until > now:
        retry = int((att.locked_until - now).total_seconds()) + 1
        raise ApiError(429, "too_many_attempts", retry_after=retry,
                       headers={"Retry-After": str(retry)})
    return att


def _count_fail(db: Session, key: str, att) -> None:
    """One more failure for `key`; LOGIN_MAX_FAILS within the window lock it."""
    now = utcnow()
    window = timedelta(minutes=settings.LOGIN_LOCK_MINUTES)
    if not att:
        att = LoginAttempt(key=key, fails=0, first_at=now)
        db.add(att)
    elif att.first_at is None or now - att.first_at > window or att.locked_until:
        att.fails, att.first_at, att.locked_until = 0, now, None
    att.fails += 1
    if att.fails >= settings.LOGIN_MAX_FAILS:
        att.locked_until = now + window
    db.commit()


@router.post("/login", response_model=AuthOut)
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    key = f"{body.email}|{_client_ip(request)}"
    att = _check_attempts(db, key)

    user = db.query(User).filter(User.email == body.email).first()
    ok = False
    if user:
        ok, needs_rehash = verify_secret(body.password, user.password_hash)
        if ok and needs_rehash:
            user.password_hash = hash_password(body.password)
    else:
        dummy_verify()

    if not ok:
        _count_fail(db, key, att)
        raise ApiError(401, "invalid_credentials")

    if att:
        db.delete(att)
    billing.claim_trial(db, user, body.device_id)
    return _auth_out(db, user)


@router.post("/reset-password", response_model=AuthOut)
def reset_password(body: ResetPasswordIn, request: Request, db: Session = Depends(get_db)):
    """2 Jan 2027: forgot password on the login screen. The account is proved with the app
    password or the recovery key set in the app; no email is sent. Both limits apply: the
    login one per email and IP, and the app lock's own (shared with unlocking the app). Every
    failure gives the same answer, so it never tells whether an email has an account. On
    success every session is ended and the user is logged in with the new password."""
    from app.api.v1.settings import _begin_attempt, _reset_fails, _verify_password, _verify_recovery
    from app.models.settings import AppSettings

    key = f"reset|{body.email}|{_client_ip(request)}"
    att = _check_attempts(db, key)
    user = db.query(User).filter(User.email == body.email).first()
    s = db.query(AppSettings).filter(AppSettings.user_id == user.id).first() if user else None
    ok = False
    if s and (s.pw_hash if body.method == "password" else s.recovery_hash):
        _begin_attempt(db, s)   # 429 while the app lock is locked
        ok = (_verify_password(s, body.credential) if body.method == "password"
              else _verify_recovery(s, body.credential))
    else:
        dummy_verify()
    if not ok:
        _count_fail(db, key, att)
        raise ApiError(401, "reset_failed")

    _reset_fails(s)
    if att:
        db.delete(att)
    user.password_hash = hash_password(body.new_password)
    user.token_version = (user.token_version or 0) + 1      # old access tokens stop working
    db.query(RefreshToken).filter(RefreshToken.user_id == user.id).update(
        {RefreshToken.revoked: True}, synchronize_session=False)
    billing.claim_trial(db, user, body.device_id)
    return _auth_out(db, user)


@router.post("/refresh", response_model=TokenPair)
def refresh(body: RefreshIn, db: Session = Depends(get_db)):
    row = (db.query(RefreshToken)
           .filter(RefreshToken.token_hash == hash_refresh_token(body.refresh_token))
           .with_for_update().first())
    if not row:
        raise ApiError(401, "invalid_refresh")
    if row.revoked:
        # Reuse of a rotated token: assume theft, revoke every session of this user.
        db.query(RefreshToken).filter(RefreshToken.user_id == row.user_id).update(
            {RefreshToken.revoked: True}, synchronize_session=False)
        db.commit()
        raise ApiError(401, "invalid_refresh")
    if row.expires_at <= utcnow():
        row.revoked = True
        db.commit()
        raise ApiError(401, "invalid_refresh")
    user = db.get(User, row.user_id)
    if not user:
        raise ApiError(401, "invalid_refresh")
    row.revoked = True
    new_token = _issue_refresh(db, user, family_id=row.family_id)
    db.commit()
    return TokenPair(access_token=create_access_token(user.id, user.token_version or 0),
                     refresh_token=new_token, expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60)


@router.post("/logout", status_code=204)
def logout(body: RefreshIn, db: Session = Depends(get_db)):
    row = db.query(RefreshToken).filter(
        RefreshToken.token_hash == hash_refresh_token(body.refresh_token)).first()
    if row and not row.revoked:
        row.revoked = True
        db.commit()
    return Response(status_code=204)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return UserOut(id=user.id, email=user.email)
