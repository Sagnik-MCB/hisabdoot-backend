import time
from datetime import date
from typing import Dict, List

from fastapi import APIRouter, Depends, Response
from sqlalchemy import case, func, update
from sqlalchemy.orm import Session

from app.core.config import settings as cfg
from app.core.database import get_db
from app.core.deps import (ensure_strong_unlock, get_current_user, require_strong_unlock, require_unlocked,
                           unlock_method)
from app.core.errors import ApiError
from app.core.security import (create_unlock_token, hash_secret, new_id, new_recovery_key,
                               normalize_recovery_key, pattern_legacy_value, verify_app_secret)
from app.models.settings import AppSettings
from app.models.transaction import Transaction
from app.models.user import User
from app.schemas.settings import (DAY_STATES, BioIn, ChangePasswordIn, KeysIn, KeysOut, OnboardIn,
                                  OnboardOut, PendingDayOut, RecoveryCommitIn, RemindersUpdate,
                                  ResetPasswordIn, SecurityUpdate, SetPatternIn, SettingsOut,
                                  UnlockIn)
from app.services.calc import counts, hidden_item_ids, today_str
from app.services.seed import ensure_settings

router = APIRouter(prefix="/settings", tags=["settings"])

MIN_REMINDERS = 10
KEY_FIELDS = ("kdf_iter", "salt_pw", "wrapped_dek_pw", "salt_rk", "wrapped_dek_rk")


def get_settings(db: Session, user: User) -> AppSettings:
    s = ensure_settings(db, user.id)
    db.commit()
    return s


def _settings_dep(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> AppSettings:
    return get_settings(db, user)


def _now_ms() -> int:
    return int(time.time() * 1000)


def _tone(s: AppSettings):
    if s.rem_tone and "://" in s.rem_tone:
        return s.rem_tone, s.rem_tone_name or "Phone tone"
    return "", "Default alarm"


def _out(s: AppSettings) -> SettingsOut:
    return SettingsOut(
        theme=s.theme or "auto", app_lock=bool(s.app_lock),
        finger=s.finger is not False, face=s.face is not False,
        rem_count=s.rem_count if s.rem_count is not None else 10,
        rem_start=s.rem_start or "21:00", rem_gap=s.rem_gap if s.rem_gap is not None else 15,
        rem_morning=s.rem_morning or "09:00",
        # the prototype's tone ids (e.g. "radar") are not phone tones: show the default alarm
        rem_tone=_tone(s)[0], rem_tone_name=_tone(s)[1],
        rem_perms=s.rem_perms or {"notif": True, "exact": True, "dnd": False, "battery": False},
        backup_auto=s.backup_auto is not False, backup_last_at=s.backup_last_at,
        backup_last_kind=s.backup_last_kind,
        onboarded=bool(s.onboarded), phone_face=s.phone_face is not False,
        morning_pending=s.morning_pending,
        days=s.days or {}, last_choice=s.last_choice or {},
        has_password=bool(s.pw_hash), has_pattern=bool(s.pattern_hash),
        has_recovery=bool(s.recovery_hash), bio_enabled=bool(s.bio_hash),
        has_keys=bool(s.wrapped_dek_pw or s.wrapped_dek_rk),
        fails=s.fails or 0, locked_until=s.locked_until or 0,
    )


# ── lockout helpers (3 fails -> 30 s, doubling, max 600 s) ───────────────────
# Break testing 09 Dec 2026: 40 guesses sent at once were all checked (the counter was read
# before any of them failed). Each attempt is now counted in one atomic UPDATE before the
# secret is checked, and the attempt that reaches the limit sets the lock in that same UPDATE,
# so parallel requests past the limit are refused before they are checked.

def _lock_ms(n):
    """locked_until for the n-th failed attempt in a row (SQL expression on `fails`)."""
    return case((n < 3, func.coalesce(AppSettings.locked_until, 0)),
                (n == 3, _now_ms() + 30_000), (n == 4, _now_ms() + 60_000),
                (n == 5, _now_ms() + 120_000), (n == 6, _now_ms() + 240_000),
                (n == 7, _now_ms() + 480_000), else_=_now_ms() + 600_000)


def _begin_attempt(db: Session, s: AppSettings) -> None:
    """Count one attempt (assumed wrong until checked) or refuse with 429 while locked."""
    n = func.coalesce(AppSettings.fails, 0) + 1
    res = db.execute(
        update(AppSettings)
        .where(AppSettings.id == s.id, func.coalesce(AppSettings.locked_until, 0) <= _now_ms())
        .values(fails=n, locked_until=_lock_ms(n))
        .execution_options(synchronize_session=False))
    db.commit()
    db.refresh(s)
    if res.rowcount == 0:
        raise ApiError(429, "too_many_attempts", locked_until=s.locked_until)


def _failed(s: AppSettings, detail: str = "invalid_credential") -> ApiError:
    """The attempt was already counted by _begin_attempt."""
    if (s.fails or 0) < 3:
        return ApiError(401, detail, fails=s.fails or 0, locked_until=0)
    return ApiError(401, detail, fails=s.fails, locked_until=s.locked_until or 0)


def _reset_fails(s: AppSettings) -> None:
    s.fails = 0
    s.locked_until = 0


def _verify_password(s: AppSettings, password: str) -> bool:
    ok, rehash = verify_app_secret(password, s.pw_hash)
    if ok and rehash:
        s.pw_hash = hash_secret(password)  # legacy SHA-256 -> Argon2id
    return ok


def _verify_pattern(s: AppSettings, pattern: str) -> bool:
    if not pattern or not pattern.isdigit():
        return False
    ok, rehash = verify_app_secret(pattern, s.pattern_hash, legacy_value=pattern_legacy_value(pattern))
    if ok and rehash:
        s.pattern_hash = hash_secret(pattern)
    return ok


def _verify_recovery(s: AppSettings, key: str) -> bool:
    norm = normalize_recovery_key(key)
    ok, rehash = verify_app_secret(norm, s.recovery_hash)
    if ok and rehash:
        s.recovery_hash = hash_secret(norm)
    return ok


# ── read / simple updates ────────────────────────────────────────────────────

@router.get("", response_model=SettingsOut)
def read_settings(s: AppSettings = Depends(_settings_dep)):
    return _out(s)


@router.patch("/theme")
def set_theme(theme: str, db: Session = Depends(get_db), s: AppSettings = Depends(_settings_dep)):
    if theme not in ("auto", "light", "dark"):
        raise ApiError(400, "invalid_theme")
    s.theme = theme
    db.commit()
    return {"theme": theme}


@router.patch("/reminders", response_model=SettingsOut)
def update_reminders(body: RemindersUpdate, db: Session = Depends(get_db),
                     s: AppSettings = Depends(_settings_dep)):
    if body.rem_count is not None and body.rem_count < MIN_REMINDERS:
        raise ApiError(422, "min_reminders")       # HIS-51: can be raised, never below 10
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(s, k, v)
    db.commit()
    return _out(s)


@router.patch("/security", dependencies=[Depends(require_strong_unlock)])
def update_security(body: SecurityUpdate, db: Session = Depends(get_db),
                    s: AppSettings = Depends(_settings_dep)):
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(s, k, v)
    db.commit()
    return {"ok": True}


def _visible_counts(db: Session, user_id: str, dates) -> dict:
    """Visible entries per date: a hidden entry or an entry of a hidden item counts nowhere."""
    dates = list(dates)
    if not dates:
        return {}
    hidden = hidden_item_ids(db, user_id)
    out = {d: 0 for d in dates}
    for t in db.query(Transaction).filter(Transaction.user_id == user_id,
                                          Transaction.date.in_(dates)).all():
        if counts(t, hidden):
            out[t.date] += 1
    return out


MAX_DAYS_PATCH = 400
MAX_CHOICES = 1000


@router.patch("/days")
def update_days(days: Dict[str, str], db: Session = Depends(get_db),
                s: AppSettings = Depends(_settings_dep)):
    """HIS-54/57/58: {date: done|none|pending}. "none" on a day that has visible entries is
    stored as "done" (decision 06 Dec 2026); nothing is deleted."""
    today = today_str()
    if len(days) > MAX_DAYS_PATCH:   # 3rd break test 10 Dec 2026
        raise ApiError(422, "too_many_days")
    for d, v in days.items():
        try:
            ok = date.fromisoformat(d).isoformat() == d
        except ValueError:
            ok = False
        if not ok or v not in DAY_STATES:
            raise ApiError(422, "validation_error")
        if d > today:
            raise ApiError(422, "future_date")
    n = _visible_counts(db, s.user_id, [d for d, v in days.items() if v == "none"])
    clean = {d: ("done" if v == "none" and n.get(d) else v) for d, v in days.items()}
    s.days = {**(s.days or {}), **clean}
    db.commit()
    return s.days


@router.get("/pending-days", response_model=List[PendingDayOut])
def pending_days(db: Session = Depends(get_db), s: AppSettings = Depends(_settings_dep)):
    """HIS-58: days still Pending, oldest first, with their visible entry count."""
    ds = sorted(d for d, v in (s.days or {}).items() if v == "pending")
    n = _visible_counts(db, s.user_id, ds)
    return [PendingDayOut(date=d, count=n[d]) for d in ds]


@router.patch("/last-choice")
def update_last_choice(choices: dict, db: Session = Depends(get_db),
                       s: AppSettings = Depends(_settings_dep)):
    # 3rd break test 10 Dec 2026: a 5 MB dict was saved and sent back with every GET /settings
    merged = {**(s.last_choice or {}), **choices}
    if (len(merged) > MAX_CHOICES
            or any(not isinstance(k, str) or len(k) > 100 or not isinstance(v, str) or len(v) > 500
                   for k, v in choices.items())):
        raise ApiError(422, "validation_error")
    s.last_choice = merged
    db.commit()
    return s.last_choice


# ── onboarding / app password / pattern ──────────────────────────────────────

@router.post("/onboard", response_model=OnboardOut)
def onboard(body: OnboardIn, db: Session = Depends(get_db), user: User = Depends(get_current_user),
            s: AppSettings = Depends(_settings_dep)):
    if s.onboarded:
        raise ApiError(409, "already_onboarded")
    s.pw_hash = hash_secret(body.password)
    s.pattern_hash = hash_secret(body.pattern) if body.pattern else ""
    s.onboarded = True
    _reset_fails(s)
    db.commit()
    return OnboardOut(**_out(s).model_dump(), unlock_token=create_unlock_token(user.id, pw_hash=s.pw_hash))


@router.post("/unlock")
def unlock(body: UnlockIn, db: Session = Depends(get_db), user: User = Depends(get_current_user),
           s: AppSettings = Depends(_settings_dep)):
    _begin_attempt(db, s)
    if body.method == "password":
        ok = _verify_password(s, body.credential)
    elif body.method == "pattern":
        ok = _verify_pattern(s, body.credential)
    else:
        ok = bool(s.bio_hash) and verify_app_secret(body.credential, s.bio_hash)[0]
    if not ok:
        raise _failed(s)
    _reset_fails(s)
    db.commit()
    return {"unlock_token": create_unlock_token(user.id, body.method, s.pw_hash),
            "expires_in": cfg.UNLOCK_TOKEN_SECONDS}


@router.post("/change-password", dependencies=[Depends(require_strong_unlock)])
def change_password(body: ChangePasswordIn, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user), s: AppSettings = Depends(_settings_dep),
                    method: str | None = Depends(unlock_method)):
    # wrong current passwords count towards the same lockout as unlocking
    _begin_attempt(db, s)
    if s.pw_hash and not _verify_password(s, body.current_password):
        raise _failed(s)
    _reset_fails(s)
    s.pw_hash = hash_secret(body.new_password)
    db.commit()
    # unlock tokens made with the old password stop working; this one replaces the caller's
    return {"ok": True, "unlock_token": create_unlock_token(user.id, method or "password", s.pw_hash),
            "expires_in": cfg.UNLOCK_TOKEN_SECONDS}


@router.post("/set-pattern", dependencies=[Depends(require_strong_unlock)])
def set_pattern(body: SetPatternIn, db: Session = Depends(get_db),
                s: AppSettings = Depends(_settings_dep)):
    s.pattern_hash = hash_secret(body.pattern) if body.pattern else ""
    db.commit()
    return {"ok": True, "has_pattern": bool(body.pattern)}


# ── recovery key (HIS-17) ────────────────────────────────────────────────────

@router.post("/recovery-key/initial", dependencies=[Depends(require_strong_unlock)])
def recovery_initial(db: Session = Depends(get_db), s: AppSettings = Depends(_settings_dep)):
    # Break testing 09 Dec 2026: before onboarding, an access token alone could make the first
    # recovery key and then reset the app password with it. Now it needs the unlock that
    # onboarding (or the password) gives.
    if not s.onboarded:
        raise ApiError(409, "not_onboarded")
    if s.recovery_hash:
        raise ApiError(409, "recovery_exists")
    key = new_recovery_key()
    s.recovery_hash = hash_secret(normalize_recovery_key(key))
    db.commit()
    return {"key": key}


@router.post("/recovery-key/prepare", dependencies=[Depends(require_strong_unlock)])
def recovery_prepare(db: Session = Depends(get_db), s: AppSettings = Depends(_settings_dep)):
    key = new_recovery_key()
    s.pending_recovery_hash = hash_secret(normalize_recovery_key(key))
    s.pending_recovery_id = new_id()
    db.commit()
    return {"key": key, "prepare_id": s.pending_recovery_id}


@router.post("/recovery-key/commit", status_code=204, dependencies=[Depends(require_strong_unlock)])
def recovery_commit(body: RecoveryCommitIn, db: Session = Depends(get_db),
                    s: AppSettings = Depends(_settings_dep)):
    if not s.pending_recovery_id or body.prepare_id != s.pending_recovery_id:
        raise ApiError(409, "invalid_prepare_id")
    s.recovery_hash = s.pending_recovery_hash
    s.pending_recovery_hash = None
    s.pending_recovery_id = None
    db.commit()
    return Response(status_code=204)


@router.post("/reset-password")
def reset_password(body: ResetPasswordIn, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user), s: AppSettings = Depends(_settings_dep)):
    _begin_attempt(db, s)
    if not s.recovery_hash or not _verify_recovery(s, body.recovery_key):
        raise _failed(s, "invalid_recovery_key")
    new_key = new_recovery_key()
    s.pw_hash = hash_secret(body.new_password)
    s.pattern_hash = ""
    s.recovery_hash = hash_secret(normalize_recovery_key(new_key))
    s.pending_recovery_hash = None
    s.pending_recovery_id = None
    _reset_fails(s)
    db.commit()
    # Client must now re-wrap its DEK (PUT /settings/keys) with the new password + new key.
    return {"unlock_token": create_unlock_token(user.id, pw_hash=s.pw_hash), "expires_in": cfg.UNLOCK_TOKEN_SECONDS,
            "new_recovery_key": new_key}


# ── envelope-encryption key material (HIS-18) ────────────────────────────────

@router.get("/keys", response_model=KeysOut)
def get_keys(s: AppSettings = Depends(_settings_dep)):
    return KeysOut(**{k: getattr(s, k) for k in KEY_FIELDS})


@router.put("/keys", response_model=KeysOut)
def put_keys(body: KeysIn, db: Session = Depends(get_db), s: AppSettings = Depends(_settings_dep),
             method: str | None = Depends(unlock_method)):
    # First upload (nothing stored yet) is allowed without unlock (onboarding); changes need a
    # password or biometric unlock (HIS-48).
    if any(getattr(s, k) for k in KEY_FIELDS):
        ensure_strong_unlock(method)
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(s, k, v)
    db.commit()
    return KeysOut(**{k: getattr(s, k) for k in KEY_FIELDS})


# ── biometric secret ─────────────────────────────────────────────────────────

@router.post("/bio", dependencies=[Depends(require_strong_unlock)])
def set_bio(body: BioIn, db: Session = Depends(get_db), s: AppSettings = Depends(_settings_dep)):
    s.bio_hash = hash_secret(body.secret)
    db.commit()
    return {"bio_enabled": True}


@router.delete("/bio", status_code=204, dependencies=[Depends(require_strong_unlock)])
def delete_bio(db: Session = Depends(get_db), s: AppSettings = Depends(_settings_dep)):
    s.bio_hash = None
    db.commit()
    return Response(status_code=204)


@router.get("/hidden-index", dependencies=[Depends(require_unlocked)])
def hidden_index(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """13 Dec 2026: everything hidden, for the phone's "which hidden things to show" picker.
    Names and notes go out encrypted; the phone opens them with the data key. Entries of a
    hidden item come with the item, so only the other hidden entries are listed one by one."""
    from app.models.plan import MonthlyPlan, PlanItem
    rows = (db.query(PlanItem, MonthlyPlan.month_key)
            .join(MonthlyPlan, PlanItem.plan_id == MonthlyPlan.id)
            .filter(MonthlyPlan.user_id == user.id, PlanItem.hidden == True,  # noqa: E712
                    PlanItem.removed == False)  # noqa: E712
            .order_by(MonthlyPlan.month_key.desc()).all())
    ids = [it.id for it, _ in rows]
    n_of: Dict[str, int] = {}
    if ids:
        for item_id, n in (db.query(Transaction.item_id, func.count(Transaction.id))
                           .filter(Transaction.user_id == user.id, Transaction.item_id.in_(ids))
                           .group_by(Transaction.item_id).all()):
            n_of[item_id] = n
    hid = set(ids) | hidden_item_ids(db, user.id)
    loose = (db.query(Transaction).filter(Transaction.user_id == user.id,
                                          Transaction.hidden == True)  # noqa: E712
             .order_by(Transaction.date.desc(), Transaction.time.desc()).limit(500).all())
    return {
        "items": [{"id": it.id, "month_key": mk, "name": None if it.enc_name else it.name,
                   "enc_name": it.enc_name, "E": it.E, "entries": n_of.get(it.id, 0)}
                  for it, mk in rows],
        "entries": [{"id": t.id, "date": t.date, "type": t.type, "amt": t.amt, "cat": t.cat,
                     "note": None if t.enc_note else t.note, "enc_note": t.enc_note}
                    for t in loose if not (t.item_id and t.item_id in hid)],
    }
