from fastapi import Body, APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import Optional

from app.core.database import get_db
from app.models.settings import AppSettings
from app.schemas.settings import SettingsOut, SecurityUpdate, RemindersUpdate
from app.core.security import hash_app_pin, verify_app_pin, new_salt, new_recovery_key

router = APIRouter(prefix="/settings", tags=["settings"])


def get_settings(db: Session) -> AppSettings:
    s = db.query(AppSettings).filter(AppSettings.id == "main").first()
    if not s:
        s = AppSettings(id="main")
        db.add(s); db.commit(); db.refresh(s)
    return s


def _out(s: AppSettings) -> SettingsOut:
    return SettingsOut(
        theme=s.theme, app_lock=s.app_lock, finger=s.finger, face=s.face,
        rem_count=s.rem_count, rem_start=s.rem_start, rem_gap=s.rem_gap,
        rem_tone=s.rem_tone, rem_tone_name=s.rem_tone_name,
        rem_perms=s.rem_perms or {},
        backup_auto=s.backup_auto, backup_last_at=s.backup_last_at,
        backup_last_kind=s.backup_last_kind,
        onboarded=s.onboarded, phone_face=s.phone_face,
        morning_pending=s.morning_pending,
        days=s.days or {}, last_choice=s.last_choice or {},
        has_password=bool(s.pw_hash), has_pattern=bool(s.pattern_hash),
    )


@router.get("", response_model=SettingsOut)
def read_settings(db: Session = Depends(get_db)):
    return _out(get_settings(db))


@router.patch("/theme")
def set_theme(theme: str, db: Session = Depends(get_db)):
    s = get_settings(db)
    if theme not in ("auto", "light", "dark"):
        raise HTTPException(400)
    s.theme = theme; db.commit()
    return {"theme": theme}


@router.patch("/reminders", response_model=SettingsOut)
def update_reminders(body: RemindersUpdate, db: Session = Depends(get_db)):
    s = get_settings(db)
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(s, k, v)
    db.commit()
    return _out(s)


@router.patch("/security")
def update_security(body: SecurityUpdate, db: Session = Depends(get_db)):
    s = get_settings(db)
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(s, k, v)
    db.commit()
    return {"ok": True}


@router.post("/change-password")
def change_password(current_password: str = Body(...), new_password: str = Body(...), db: Session = Depends(get_db)):
    s = get_settings(db)
    if s.pw_hash and not verify_app_pin(current_password, s.pw_hash):
        raise HTTPException(401, detail="Current password incorrect")
    s.salt = new_salt()
    s.pw_hash = hash_app_pin(new_password)
    db.commit()
    return {"ok": True}


@router.post("/set-pattern")
def set_pattern(pattern: str = Body(..., embed=True), db: Session = Depends(get_db)):
    s = get_settings(db)
    # pattern is digit string "03678", normalise to 0-indexed
    normalised = "".join(str(int(c) - 1) for c in pattern if c.isdigit())
    s.pattern_hash = hash_app_pin(normalised)
    db.commit()
    return {"ok": True}


@router.post("/new-recovery-key")
def create_recovery_key(db: Session = Depends(get_db)):
    s = get_settings(db)
    key = new_recovery_key()
    s.recovery_hash = hash_app_pin(key.replace("-", ""))
    db.commit()
    return {"key": key}


@router.post("/unlock")
def unlock(credential: str = Body(...), type: str = Body("password"), db: Session = Depends(get_db)):
    """Verify password or pattern. Returns 200 if valid."""
    s = get_settings(db)
    from app.services.calc import today_str
    import time
    if s.locked_until and s.locked_until > int(time.time() * 1000):
        raise HTTPException(429, detail="Too many attempts")
    ok = False
    if type == "password":
        ok = verify_app_pin(credential, s.pw_hash)
    elif type == "pattern":
        normalised = "".join(str(int(c) - 1) for c in credential if c.isdigit())
        ok = verify_app_pin(normalised, s.pattern_hash)
    if not ok:
        s.fails = (s.fails or 0) + 1
        if s.fails >= 3:
            import time as _time
            delay = min(600, 30 * 2 ** (s.fails - 3))
            s.locked_until = int(_time.time() * 1000) + delay * 1000
        db.commit()
        raise HTTPException(401, detail="Invalid credential")
    s.fails = 0; s.locked_until = 0
    db.commit()
    return {"unlocked": True}


@router.patch("/days")
def update_days(days: dict, db: Session = Depends(get_db)):
    s = get_settings(db)
    current = s.days or {}
    current.update(days)
    s.days = current
    db.commit()
    return s.days


@router.patch("/last-choice")
def update_last_choice(choices: dict, db: Session = Depends(get_db)):
    s = get_settings(db)
    current = s.last_choice or {}
    current.update(choices)
    s.last_choice = current
    db.commit()
    return s.last_choice


@router.post("/onboard")
def onboard(password: str = Body(..., embed=True), db: Session = Depends(get_db)):
    s = get_settings(db)
    s.pw_hash = hash_app_pin(password)
    s.salt = new_salt()
    s.onboarded = True
    db.commit()
    return _out(s)


@router.post("/reset-password")
def reset_password(recovery_key: str = Body(...), new_password: str = Body(...), db: Session = Depends(get_db)):
    s = get_settings(db)
    import time
    if s.locked_until and s.locked_until > int(time.time() * 1000):
        raise HTTPException(429, detail="Too many attempts")
    if not s.recovery_hash or not verify_app_pin(recovery_key.replace("-", "").upper(), s.recovery_hash):
        s.fails = (s.fails or 0) + 1
        if s.fails >= 3:
            s.locked_until = int(time.time() * 1000) + min(600, 30 * 2 ** min(s.fails - 3, 5)) * 1000
        db.commit()
        raise HTTPException(401, detail="Invalid recovery key")
    if not new_password:
        raise HTTPException(422, detail="Password required")
    s.pw_hash = hash_app_pin(new_password)
    s.salt = new_salt()
    s.fails = 0
    s.locked_until = 0
    db.commit()
    return {"ok": True}
