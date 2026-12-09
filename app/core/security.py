"""Hashing + token helpers.

* Login passwords, app password, pattern, recovery key, bio secret: Argon2id.
* Legacy app hashes (prototype scheme sha256("hisabdoot|" + value)) still verify and are
  re-hashed to Argon2id on the first successful verify.
* JWTs: access (typ=access, 15 min) and unlock (typ=unlock, 600 s).
* Refresh tokens: opaque random strings, stored as SHA-256 (high entropy, so a fast hash is fine).
"""
import hashlib
import hmac
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from jose import ExpiredSignatureError, JWTError, jwt

from .config import settings

# OWASP minimum recommended Argon2id parameters (m=19 MiB, t=2, p=1).
_ph = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)

_LEGACY_RE = re.compile(r"^[0-9a-f]{64}$")


def new_id() -> str:
    return uuid.uuid4().hex


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ── Argon2id ──────────────────────────────────────────────────────────────────

def hash_secret(value: str) -> str:
    return _ph.hash(value)


def verify_secret(value: str, stored: str) -> Tuple[bool, bool]:
    """Return (ok, needs_rehash). Never raises."""
    if not stored or value is None:
        return False, False
    try:
        ok = _ph.verify(stored, value)
        return ok, _ph.check_needs_rehash(stored)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False, False


# Login password (users table)
def hash_password(password: str) -> str:
    return hash_secret(password)


def verify_password(plain: str, hashed: str) -> bool:
    return verify_secret(plain, hashed)[0]


_DUMMY_HASH = None


def dummy_verify() -> None:
    """Spend the same time as a real verify (user enumeration hardening)."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_secret("dummy-password-for-timing")
    verify_secret("not-the-password", _DUMMY_HASH)


# ── app password / pattern / recovery key (settings row) ─────────────────────

def legacy_hash_app_pin(value: str) -> str:
    """Prototype scheme: SHA-256 of 'hisabdoot|' + value."""
    return hashlib.sha256(f"hisabdoot|{value}".encode()).hexdigest()


def is_legacy_hash(stored: str) -> bool:
    return bool(stored) and bool(_LEGACY_RE.match(stored))


def verify_app_secret(value: str, stored: str, legacy_value: Optional[str] = None) -> Tuple[bool, bool]:
    """Verify an app secret against Argon2id or the legacy SHA-256 scheme.

    `legacy_value` is the representation the legacy scheme hashed (e.g. 0-indexed pattern).
    Returns (ok, needs_rehash)."""
    if not stored:
        return False, False
    if is_legacy_hash(stored):
        lv = value if legacy_value is None else legacy_value
        ok = hmac.compare_digest(legacy_hash_app_pin(lv), stored)
        return ok, ok
    return verify_secret(value, stored)


def normalize_recovery_key(key: str) -> str:
    return re.sub(r"[\s\-]", "", key or "").upper()


def pattern_legacy_value(pattern: str) -> str:
    """Legacy prototype stored the pattern 0-indexed ("12369" -> "01258")."""
    return "".join(str(int(c) - 1) for c in pattern if c.isdigit())


def new_recovery_key() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # 32 symbols -> no modulo bias
    raw = secrets.token_bytes(16)
    chars = [alphabet[b % len(alphabet)] for b in raw]
    return "-".join("".join(chars[i:i + 4]) for i in range(0, 16, 4))


# ── refresh tokens ───────────────────────────────────────────────────────────

def new_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ── JWT ───────────────────────────────────────────────────────────────────────

def create_token(sub: str, typ: str, ttl: timedelta, **claims) -> str:
    now = utcnow()
    payload = {"sub": sub, "typ": typ, "iat": int(now.timestamp()),
               "exp": int((now + ttl).timestamp()), "jti": secrets.token_hex(8), **claims}
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def create_access_token(user_id: str, token_version: int = 0) -> str:
    return create_token(user_id, "access", timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
                        tv=token_version)


def password_key(pw_hash: Optional[str]) -> str:
    """Short fingerprint of the stored app password hash. Unlock tokens carry it, so a password
    change or reset ends every unlock made before it (break testing 09 Dec 2026)."""
    return hashlib.sha256((pw_hash or "").encode()).hexdigest()[:16]


def create_unlock_token(user_id: str, method: str = "password", pw_hash: Optional[str] = "") -> str:
    """`m` says how the user unlocked (password | pattern | bio), see HIS-48; `pk` ties the
    token to the current app password."""
    return create_token(user_id, "unlock", timedelta(seconds=settings.UNLOCK_TOKEN_SECONDS), m=method,
                        pk=password_key(pw_hash))


class TokenExpired(Exception):
    pass


def decode_token(token: str, typ: Optional[str] = None) -> Optional[dict]:
    """Decode a JWT. Raises TokenExpired when expired; returns None when invalid."""
    try:
        data = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    except ExpiredSignatureError:
        raise TokenExpired()
    except JWTError:
        return None
    if typ and data.get("typ") != typ:
        return None
    return data
