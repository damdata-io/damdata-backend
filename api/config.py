"""
Application Configuration and Environment Settings using Pydantic Settings.
"""

from functools import lru_cache
from typing import Any

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings validated via Pydantic."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Project metadata
    PROJECT_NAME: str = "DamData CEE Company Intelligence API"
    VERSION: str = "1.0.0"
    API_V1_STR: str = "/api/v1"
    ENVIRONMENT: str = Field(default="development", description="development, staging, production, test")
    DEBUG: bool = False

    @field_validator("ENVIRONMENT")
    @classmethod
    def validate_environment(cls, v: str) -> str:
        env = v.lower().strip()
        if env not in ("development", "staging", "production", "test"):
            raise ValueError(f"Invalid ENVIRONMENT: '{v}'. Must be one of: development, staging, production, test.")
        return env

    @property
    def is_production(self) -> bool:
        """Returns True if the application is running in production mode."""
        return self.ENVIRONMENT.lower() == "production"

    @property
    def is_development(self) -> bool:
        """Returns True if running in development or test environment."""
        return self.ENVIRONMENT.lower() in ("development", "test")

    @property
    def is_staging(self) -> bool:
        """Returns True if running in staging environment."""
        return self.ENVIRONMENT.lower() == "staging"

    # PostgreSQL Database Configuration
    DB_HOST: str = "127.0.0.1"
    DB_PORT: int = 5432
    DB_NAME: str = "damdata"
    DB_USER: str = "postgres"
    DB_PASS: str = ""
    DB_MIN_CONNECTIONS: int = 2
    DB_MAX_CONNECTIONS: int = 20
    DB_TIMEOUT: float = 10.0

    # Redis Configuration for Distributed Rate Limiting & Caching (Optional)
    REDIS_URL: str | None = Field(
        default=None,
        description="Optional Redis URL for distributed rate limiting & caching (e.g. redis://127.0.0.1:6379/0). If omitted, rate limiting runs in-memory.",
    )
    REDIS_RATE_LIMIT_ENABLED: bool = True

    # Sentry Error Tracking & Performance Monitoring
    SENTRY_DSN: str | None = None
    SENTRY_TRACES_SAMPLE_RATE: float = 0.2

    # JWT & Session Authentication
    JWT_SECRET: str = Field(
        default="damdata_super_secret_jwt_signing_key_change_in_prod", description="Secret key for JWT"
    )
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 30
    FEATUREBASE_JWT_SECRET: str | None = Field(
        default=None,
        description="Secret key for Featurebase SSO JWT signing (Settings -> Access & Security -> Security)",
    )

    # Internal & Admin Swagger Docs HTTP Basic Auth Credentials
    DOCS_ADMIN_USER: str = Field(default="admin", description="Username for /internal/docs and /admin/docs")
    DOCS_ADMIN_PASSWORD: str = Field(
        default="damdata_admin_docs_secret_change_me",
        description="Password for /internal/docs and /admin/docs",
    )

    # CORS Settings - Strictly whitelist trusted domain origins (never wildcard *)
    CORS_ORIGINS: list[str] = [
        "http://localhost:3000",
        "http://localhost:3001",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:3001",
        "https://damdata.io",
        "https://www.damdata.io",
        "https://app.damdata.io",
        "https://dev.damdata.io",
        "https://damdata-web.koloseki2002.workers.dev",
        "https://damdata.pl",
        "https://www.damdata.pl",
        "https://app.damdata.pl",
    ]

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def assemble_cors_origins(cls, v: Any) -> list[str]:
        """Ensures CORS origins are parsed cleanly and prevents wildcard * when credentials are enabled."""
        if isinstance(v, str):
            v_str = v.strip()
            if v_str.startswith("[") and v_str.endswith("]"):
                import json

                try:
                    parsed = json.loads(v_str)
                    if isinstance(parsed, list):
                        return [str(i).strip() for i in parsed if str(i).strip() != "*"]
                except Exception:
                    pass
            return [i.strip() for i in v_str.split(",") if i.strip() and i.strip() != "*"]
        elif isinstance(v, (list, tuple)):
            return [str(i).strip() for i in v if str(i).strip() != "*"]
        return v

    # Stripe Payments & Invoicing Settings
    STRIPE_SECRET_KEY: str | None = None
    STRIPE_PUBLISHABLE_KEY: str | None = None
    STRIPE_WEBHOOK_SECRET: str | None = None
    STRIPE_BASIC_MONTHLY_PRICE_ID: str | None = None
    STRIPE_BASIC_YEARLY_PRICE_ID: str | None = None
    STRIPE_PRO_MONTHLY_PRICE_ID: str | None = None
    STRIPE_PRO_YEARLY_PRICE_ID: str | None = None
    FRONTEND_URL: str = "http://localhost:3000"

    # AI Support Copilot & Models Configuration
    AI_PROVIDER: str = "gemini"  # "gemini", "deepseek", "openai", "mock"
    AI_MODEL: str = "gemini-2.0-flash"
    GEMINI_API_KEY: str | None = None
    DEEPSEEK_API_KEY: str | None = None
    OPENAI_API_KEY: str | None = None
    SUPPORT_EMAIL_RECIPIENT: str = "support@damdata.io"

    # Transactional Email Settings (Resend / SMTP)
    RESEND_API_KEY: str | None = None
    EMAIL_FROM: str = "DamData <contact@damdata.io>"
    ADMIN_NOTIFICATION_EMAIL: str = "contact@damdata.io"
    EMAIL_ENABLED: bool = True

    @property
    def database_conn_str(self) -> str:
        """Constructs psycopg connection string."""
        return (
            f"host={self.DB_HOST} port={self.DB_PORT} dbname={self.DB_NAME} user={self.DB_USER} password={self.DB_PASS}"
        )


@lru_cache
def get_settings() -> Settings:
    """Returns cached application settings instance."""
    return Settings()
