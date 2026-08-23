"""
Application Configuration and Environment Settings using Pydantic Settings.
"""

from functools import lru_cache

from pydantic import Field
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
    ENVIRONMENT: str = Field(default="development", description="development, staging, production")
    DEBUG: bool = False

    # PostgreSQL Database Configuration
    DB_HOST: str = "127.0.0.1"
    DB_PORT: int = 5432
    DB_NAME: str = "damdata"
    DB_USER: str = "postgres"
    DB_PASS: str = ""
    DB_MIN_CONNECTIONS: int = 2
    DB_MAX_CONNECTIONS: int = 20
    DB_TIMEOUT: float = 10.0

    # Sentry Error Tracking & Performance Monitoring
    SENTRY_DSN: str | None = None
    SENTRY_TRACES_SAMPLE_RATE: float = 0.2

    # CORS Settings
    CORS_ORIGINS: list[str] = ["*"]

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
