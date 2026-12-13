import json
from typing import List

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Origins that must always be allowed: Capacitor (Android uses https://localhost,
# iOS uses capacitor://localhost) and plain localhost for local dev.
ALWAYS_ALLOWED_ORIGINS = ["https://localhost", "http://localhost", "capacitor://localhost"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Required: no defaults. Local dev uses local Postgres, live uses Railway Postgres.
    DATABASE_URL: str
    SECRET_KEY: str

    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 30
    UNLOCK_TOKEN_SECONDS: int = 600
    LOGIN_MAX_FAILS: int = 5
    LOGIN_LOCK_MINUTES: int = 15
    # Subscription (13 Dec 2026). The service account JSON (Play Console → API access) is
    # pasted whole into the env var; without it no purchase can be checked or accepted.
    SUBSCRIPTION_ENFORCED: bool = True
    GOOGLE_PLAY_PACKAGE_NAME: str = "dev.sagnikstudio.hisabdoot"
    GOOGLE_PLAY_SERVICE_ACCOUNT_JSON: str = ""
    # Shared secret in the Pub/Sub push URL for Play's real-time notifications (?token=...)
    GOOGLE_PLAY_RTDN_TOKEN: str = ""
    SUBSCRIPTION_PRODUCTS: str = "hd_monthly,hd_quarterly,hd_half_yearly,hd_yearly"
    CORS_ORIGINS: str = (
        '["http://localhost:5173","http://localhost:3000",'
        '"https://hisabdoot-frontend-production.up.railway.app"]'
    )

    @field_validator("DATABASE_URL")
    @classmethod
    def _pg_only(cls, v: str) -> str:
        v = v.strip()
        # Railway / Heroku style URLs
        if v.startswith("postgres://"):
            v = "postgresql+psycopg2://" + v[len("postgres://"):]
        elif v.startswith("postgresql://"):
            v = "postgresql+psycopg2://" + v[len("postgresql://"):]
        if not v.startswith("postgresql"):
            raise ValueError("DATABASE_URL must be a PostgreSQL URL (SQLite is not supported)")
        return v

    @field_validator("SECRET_KEY")
    @classmethod
    def _secret(cls, v: str) -> str:
        if len(v.strip()) < 16:
            raise ValueError("SECRET_KEY must be set (at least 16 characters)")
        return v

    @property
    def subscription_products(self) -> List[str]:
        return [p.strip() for p in self.SUBSCRIPTION_PRODUCTS.split(",") if p.strip()]

    @property
    def cors_origins_list(self) -> List[str]:
        try:
            origins = list(json.loads(self.CORS_ORIGINS))
        except Exception:
            origins = [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]
        for o in ALWAYS_ALLOWED_ORIGINS:
            if o not in origins:
                origins.append(o)
        return origins


settings = Settings()
