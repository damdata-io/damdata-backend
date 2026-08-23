"""
Authentication and API Key Pydantic Schemas.
"""

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, Field


class PlanTier(StrEnum):
    """Supported SaaS Subscription Tiers."""

    TRIAL = "TRIAL"
    BASIC = "BASIC"
    PRO = "PRO"
    ENTERPRISE = "ENTERPRISE"
    PARTNER = "PARTNER"


# Configuration and default limits per subscription tier
TIER_CONFIG = {
    PlanTier.TRIAL: {
        "rate_limit_per_minute": 10,
        "monthly_quota": 50,
        "has_api_access": True,
        "description": "7-day evaluation trial with basic API access",
    },
    PlanTier.BASIC: {
        "rate_limit_per_minute": 0,
        "monthly_quota": 500,
        "has_api_access": False,
        "description": "Web portal access only (no programmatic API access)",
    },
    PlanTier.PRO: {
        "rate_limit_per_minute": 120,
        "monthly_quota": 10000,
        "has_api_access": True,
        "description": "Full B2B REST API access for sales and POS teams",
    },
    PlanTier.ENTERPRISE: {
        "rate_limit_per_minute": 600,
        "monthly_quota": None,
        "has_api_access": True,
        "description": "High-throughput dedicated API access for banks and CRMs",
    },
    PlanTier.PARTNER: {
        "rate_limit_per_minute": 1200,
        "monthly_quota": None,
        "has_api_access": True,
        "description": "Strategic data feed partner for CEE regional expansion",
    },
}


class ApiKeyRecord(BaseModel):
    """Database model representation for an active API Key."""

    id: UUID
    name: str
    prefix: str
    key_hash: str
    tier: PlanTier
    rate_limit_per_minute: int
    monthly_quota: int | None = None
    is_active: bool
    expires_at: datetime | None = None
    last_used_at: datetime | None = None
    created_at: datetime


class ApiKeyCreateRequest(BaseModel):
    """Request schema for creating a new API key."""

    name: str = Field(min_length=3, max_length=100, description="Human-readable name for the client or integration")
    tier: PlanTier = Field(
        default=PlanTier.PRO, description="Subscription Tier (TRIAL, BASIC, PRO, ENTERPRISE, PARTNER)"
    )
    rate_limit_per_minute: int | None = Field(default=None, ge=1, le=5000, description="Custom rate limit override")
    monthly_quota: int | None = Field(default=None, ge=1, description="Custom monthly record quota override")
    expires_days: int | None = Field(default=None, ge=1, le=3650, description="Days until key expiration")


class ApiKeyCreatedResponse(BaseModel):
    """Response returned ONLY ONCE upon key creation containing the raw secret."""

    id: UUID
    name: str
    prefix: str
    tier: PlanTier
    rate_limit_per_minute: int
    monthly_quota: int | None = None
    expires_at: datetime | None = None
    raw_key: str = Field(description="The full secret API key. Store safely, this will NOT be shown again!")


class ApiKeyInfoResponse(BaseModel):
    """Safe metadata representation for display in user dashboard."""

    id: UUID
    name: str
    prefix: str
    tier: PlanTier
    rate_limit_per_minute: int
    monthly_quota: int | None = None
    is_active: bool
    expires_at: datetime | None = None
    last_used_at: datetime | None = None
    created_at: datetime
