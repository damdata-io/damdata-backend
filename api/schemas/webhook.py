"""
Webhook and Incremental Feed Pydantic Schemas.
"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field, HttpUrl

from api.schemas.company import CompanyListItem


class WebhookCreateRequest(BaseModel):
    """Schema for registering a customer webhook endpoint."""

    name: str = Field(min_length=3, max_length=100, description="Integration name (e.g. 'HubSpot Production Feed')")
    url: HttpUrl = Field(description="Target HTTPS callback URL where payloads will be POSTed")
    events: list[str] = Field(
        default=["company.created"], description="Subscribed events: 'company.created', 'company.updated'"
    )
    filter_pkd: list[str] | None = Field(default=None, description="Optional target PKD codes filter")
    filter_voivodeship: str | None = Field(default=None, description="Optional target Voivodeship filter")


class WebhookResponse(BaseModel):
    """Schema representing an active webhook integration."""

    id: UUID
    name: str
    url: str
    secret: str = Field(description="HMAC SHA-256 signing secret for verifying payload integrity")
    events: list[str]
    filter_pkd: list[str] | None = None
    filter_voivodeship: str | None = None
    is_active: bool
    api_key_id: UUID | None = None
    user_id: UUID | None = None
    created_at: datetime
    updated_at: datetime


class WebhookDeliveryResponse(BaseModel):
    """Schema representing a single delivery attempt log."""

    id: UUID
    webhook_id: UUID
    event_type: str
    status: str = Field(description="SUCCESS, PENDING, FAILED")
    status_code: int | None = None
    attempts: int
    max_attempts: int = 3
    error_message: str | None = None
    created_at: datetime
    delivered_at: datetime | None = None


class WebhookTestResponse(BaseModel):
    """Response returned when triggering a live webhook test ping."""

    success: bool
    status_code: int | None = None
    response_time_ms: float
    message: str


class DirectWebhookTestRequest(BaseModel):
    """Schema for triggering an ad-hoc test ping to an arbitrary webhook URL."""

    webhook_url: HttpUrl = Field(description="Docelowy adres URL webhooka do przetestowania")
    secret: str | None = Field(
        default=None,
        description="Opcjonalny sekret do podpisu HMAC-SHA256. Jeśli nie podano, używany jest sekret zarejestrowanego webhooka lub generowany automatycznie.",
    )


class CompanyFeedResponse(BaseModel):
    """Response returned by incremental change data capture (CDC) feed."""

    items: list[CompanyListItem]
    count: int
    next_since_cursor: datetime | None = Field(
        default=None,
        description="Pass this timestamp as ?since=<value> on your next polling cycle to fetch new changes incrementally.",
    )
    has_more: bool
