from typing import Literal, Optional
from pathlib import Path
from urllib.parse import urlparse

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


DEFAULT_SECRET_KEY = "dev-secret-key-change-me"
DEFAULT_SCRAPER_API_KEY = "dev-scraper-key-change-me"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://jobell:jobell@localhost:5433/jobell"
    redis_url: str = "redis://localhost:6380/0"
    cors_origins: str = "http://localhost:3001"
    app_env: Literal["development", "test", "production"] = "development"

    secret_key: str = DEFAULT_SECRET_KEY
    scraper_api_key: str = DEFAULT_SCRAPER_API_KEY
    sync_drop_threshold: float = Field(default=0.5, ge=0, lt=1)
    sync_confirmation_interval_seconds: int = Field(default=3600, gt=0)
    access_token_expire_minutes: int = Field(default=15, gt=0)
    refresh_token_expire_days: int = Field(default=30, gt=0, le=90)
    refresh_rotation_grace_seconds: int = Field(default=10, ge=1, le=30)

    login_rate_limit: int = Field(default=5, gt=0)
    login_rate_window_seconds: int = Field(default=60, gt=0)
    signup_rate_limit: int = Field(default=10, gt=0)
    signup_rate_window_seconds: int = Field(default=60 * 60, gt=0)
    oauth_rate_limit: int = Field(default=20, gt=0)
    oauth_rate_window_seconds: int = Field(default=60, gt=0)

    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8001/api/auth/google/callback"

    frontend_url: str = "http://localhost:3001"
    backend_url: str = "http://localhost:8001"

    smtp_host: str = ""
    smtp_port: int = Field(default=587, gt=0, le=65535)
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_email: str = ""
    smtp_starttls: bool = True
    email_verification_expire_hours: int = Field(default=24, gt=0)
    job_alert_poll_seconds: int = Field(default=5, ge=1, le=60)
    job_alert_max_attempts: int = Field(default=8, ge=1, le=20)
    job_alert_stale_worker_seconds: int = Field(default=180, ge=60)
    job_alert_overdue_seconds: int = Field(default=300, gt=0)
    job_alert_failure_window_seconds: int = Field(default=3600, gt=0)
    job_alert_stale_source_seconds: int = Field(default=10800, gt=0)
    job_board_manifest: Optional[Path] = None
    job_board_policy_revision: Optional[int] = Field(default=None, ge=1, le=9_223_372_036_854_775_807)

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @model_validator(mode="after")
    def validate_production_security(self) -> "Settings":
        if not self.is_production:
            return self

        errors: list[str] = []
        if self.secret_key == DEFAULT_SECRET_KEY or len(self.secret_key.encode()) < 32:
            errors.append("SECRET_KEY must be changed and contain at least 32 bytes")
        if self.scraper_api_key == DEFAULT_SCRAPER_API_KEY or len(self.scraper_api_key.encode()) < 32:
            errors.append("SCRAPER_API_KEY must be changed and contain at least 32 bytes")
        if self.access_token_expire_minutes > 30:
            errors.append("ACCESS_TOKEN_EXPIRE_MINUTES must not exceed 30 in production")
        if not self.google_client_id or not self.google_client_secret:
            errors.append("GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET are required")
        if urlparse(self.redis_url).scheme not in {"redis", "rediss"}:
            errors.append("REDIS_URL must use redis:// or rediss://")
        if urlparse(self.google_redirect_uri).scheme != "https":
            errors.append("GOOGLE_REDIRECT_URI must use HTTPS")
        if urlparse(self.frontend_url).scheme != "https":
            errors.append("FRONTEND_URL must use HTTPS")
        if urlparse(self.backend_url).scheme != "https":
            errors.append("BACKEND_URL must use HTTPS")
        if not self.smtp_host or not self.smtp_from_email:
            errors.append("SMTP_HOST and SMTP_FROM_EMAIL are required")
        if not self.cors_origins_list or "*" in self.cors_origins_list:
            errors.append("CORS_ORIGINS must list explicit origins")
        if any(urlparse(origin).scheme != "https" for origin in self.cors_origins_list):
            errors.append("every production CORS origin must use HTTPS")
        if errors:
            raise ValueError("Invalid production configuration: " + "; ".join(errors))
        return self


settings = Settings()
