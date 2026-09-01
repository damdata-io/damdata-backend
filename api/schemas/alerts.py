"""
Pydantic Schemas for Saved Searches & Daily Lead Alerts.
"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class LeadAlertFilters(BaseModel):
    """Normalized filter parameters stored in an alert."""

    voivodeship: str | None = Field(default=None, description="Voivodeship name (e.g. MAZOWIECKIE)")
    city: str | None = Field(default=None, description="City name")
    pkd: list[str] | None = Field(default=None, description="PKD / NACE industry codes (e.g. ['62.01.Z'])")
    legal_form: str | None = Field(
        default=None, description="Legal form (SOLE_PROPRIETORSHIP, LLC, JOINT_STOCK, PARTNERSHIP)"
    )
    is_vat_active: bool | None = Field(default=None, description="Filter by active VAT White List status")
    has_email: bool | None = Field(default=None, description="Only companies with verified email")
    has_phone: bool | None = Field(default=None, description="Only companies with verified phone/mobile")
    has_website: bool | None = Field(default=None, description="Only companies with active website")
    custom_domain_only: bool | None = Field(
        default=None, description="Only companies with corporate domain email (@company.com)"
    )

    model_config = ConfigDict(extra="ignore")


class LeadAlertCreate(BaseModel):
    """Payload to create a new saved search / lead alert."""

    name: str = Field(..., min_length=2, max_length=255, description="Descriptive alert title")
    filters: LeadAlertFilters = Field(default_factory=LeadAlertFilters, description="Filter parameters")
    frequency: str = Field(default="DAILY", pattern="^(DAILY|WEEKLY)$", description="Alert cadence (DAILY / WEEKLY)")


class LeadAlertUpdate(BaseModel):
    """Payload to update an existing alert."""

    name: str | None = Field(default=None, min_length=2, max_length=255)
    filters: LeadAlertFilters | None = None
    frequency: str | None = Field(default=None, pattern="^(DAILY|WEEKLY)$")
    is_active: bool | None = None


class LeadAlertResponse(BaseModel):
    """Full lead alert response model."""

    id: UUID
    user_id: UUID
    name: str
    filters: LeadAlertFilters
    frequency: str
    is_active: bool
    last_sent_at: datetime | None = None
    last_lead_count: int = 0
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class LeadAlertListResponse(BaseModel):
    """List response with tier quota metadata."""

    items: list[LeadAlertResponse]
    active_count: int
    limit: int
    tier: str
