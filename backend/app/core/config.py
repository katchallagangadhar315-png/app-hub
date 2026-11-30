"""Core application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
ROOT_DIR = Path(__file__).resolve().parents[3]
DEFAULT_INSECURE_KEYS = {
    "change-me-to-a-long-random-secret-key-in-production",
    "dev-super-secret-enterprise-app-hub-key-2026",
    "secret",
    "changeme",
}


def normalize_database_url(raw_url: str) -> str:
    """Convert Render-style postgres:// URLs into SQLAlchemy postgresql+psycopg2:// URLs."""
    url = (raw_url or "").strip()
    if url.startswith("postgres://"):
        return "postgresql+psycopg2://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg2://" + url[len("postgresql://") :]
    return url


class Settings(BaseSettings):
    """Typed application settings backed by .env and environment variables."""

    APP_NAME: str = "App Hub"
    ENVIRONMENT: str = "development"
    DEBUG: bool = False
    ENABLE_DOCS: bool = False
    SECRET_KEY: str = "change-me-to-a-long-random-secret-key-in-production"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    RESET_TOKEN_EXPIRE_MINUTES: int = 30
    ALLOW_SELF_REGISTRATION: bool = True

    DATABASE_URL: str = "sqlite:///./app_hub.db"
    CORS_ORIGINS: str = ""

    COOKIE_SECURE: bool = False
    COOKIE_SAMESITE: str = "lax"
    RATE_LIMIT_AUTH_PER_MINUTE: int = 30
    HEALTH_CHECK_INTERVAL_MINUTES: int = 5

    # Optional Demo User Seed
    SEED_DEMO_USER: bool = False
    DEMO_USER_EMAIL: str = "demo@apphub.local"
    DEMO_USER_PASSWORD: str = "Demo@123456"
    DEMO_USER_NAME: str = "Demo User"

    # Per-user limits & retention
    MAX_APPS_PER_USER: int = 200
    TRASH_RETENTION_DAYS: int = 30

    # Hub AI Assistant
    AI_ENABLED: bool = True
    LLM_PROVIDER: str = "anthropic"
    LLM_API_KEY: str = ""
    LLM_MODEL: str = "claude-sonnet-4-20250514"
    ENABLE_WEB_LOOKUP: bool = False
    AI_RATE_LIMIT_PER_MINUTE: int = 20
    AI_DAILY_LIMIT: int = 200
    AI_MONTHLY_TOKEN_CAP: int = 1000000

    UPLOAD_DIR: Path = BACKEND_DIR / "app" / "uploads"
    FRONTEND_DIR: Path = ROOT_DIR / "frontend"
    MAX_UPLOAD_SIZE_BYTES: int = 1024 * 1024  # 1 MB

    model_config = SettingsConfigDict(
        env_file=(str(ROOT_DIR / ".env"), str(BACKEND_DIR / ".env"), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def cors_origins_list(self) -> List[str]:
        """Parse comma-separated CORS origins into a clean list (never '*' with credentials)."""
        return [
            origin.strip()
            for origin in self.CORS_ORIGINS.split(",")
            if origin.strip() and origin.strip() != "*"
        ]

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT.lower() == "production"

    @property
    def docs_enabled(self) -> bool:
        return (not self.is_production) or self.ENABLE_DOCS

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def normalize_db_url(cls, v: str) -> str:
        return normalize_database_url(str(v or "sqlite:///./app_hub.db"))

    @field_validator("COOKIE_SAMESITE")
    @classmethod
    def validate_cookie_samesite(cls, v: str) -> str:
        clean = (v or "lax").strip().lower()
        if clean not in ("lax", "strict", "none"):
            raise ValueError("COOKIE_SAMESITE must be one of: lax, strict, none")
        return clean

    @field_validator("SECRET_KEY")
    @classmethod
    def validate_secret_key(cls, v: str) -> str:
        if not v or len(v) < 16:
            raise ValueError("SECRET_KEY must be at least 16 characters long")
        return v

    @model_validator(mode="after")
    def validate_production_settings(self) -> "Settings":
        if self.is_production:
            if len(self.SECRET_KEY) < 32 or self.SECRET_KEY in DEFAULT_INSECURE_KEYS:
                raise ValueError(
                    "In production, SECRET_KEY must be set to a unique random secret (>= 32 characters)."
                )
        return self


@lru_cache
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()


settings = get_settings()
