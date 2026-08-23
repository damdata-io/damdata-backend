"""
Healthcheck Schemas.
"""

from datetime import datetime

from pydantic import BaseModel, Field


class DatabaseHealth(BaseModel):
    """Database connectivity status details."""

    status: str = Field(description="connected, disconnected, error")
    latency_ms: float | None = Field(default=None, description="Database ping response time in milliseconds")
    error: str | None = Field(default=None, description="Error message if disconnected")


class HealthResponse(BaseModel):
    """System health check response."""

    status: str = Field(description="healthy, degraded, unhealthy")
    app: str = Field(description="Application Name")
    version: str = Field(description="Application Version")
    environment: str = Field(description="Current Environment")
    timestamp: datetime = Field(description="Current Server UTC Timestamp")
    database: DatabaseHealth = Field(description="Database Health Details")
