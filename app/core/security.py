import hashlib
import secrets
import base64
from datetime import datetime, timedelta
from typing import Optional
from jose import JWTError, jwt
from passlib.context import CryptContext
from .config import settings

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def hash_password(password: str) -> str:
    """Hash password with bcrypt."""
    return pwd_context.hash(password)


def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)


def hash_app_pin(value: str) -> str:
    """SHA-256 hash prefixed with app salt (mirrors the prototype's hashStr)."""
    return hashlib.sha256(f"hisabdoot|{value}".encode()).hexdigest()


def verify_app_pin(value: str, stored_hash: str) -> bool:
    return hash_app_pin(value) == stored_hash


def new_recovery_key() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    raw = secrets.token_bytes(16)
    s = ""
    for i, v in enumerate(raw):
        s += alphabet[v % len(alphabet)]
        if i % 4 == 3 and i < 15:
            s += "-"
    return s


def new_salt() -> str:
    return base64.b64encode(secrets.token_bytes(16)).decode()


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    to_encode = data.copy()
    expire = datetime.utcnow() + (expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def decode_token(token: str) -> Optional[dict]:
    try:
        return jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    except JWTError:
        return None
