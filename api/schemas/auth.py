"""
Pydantic Schemas for Authentication, User Sessions, API Keys, Plan Tiers, and Profile.
"""

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, Field


class PlanTier(StrEnum):
    TRIAL = "TRIAL"
    BASIC = "BASIC"
    PRO = "PRO"
    ENTERPRISE = "ENTERPRISE"
    PARTNER = "PARTNER"


TIER_CONFIG = {
    PlanTier.TRIAL: {
        "rate_limit_per_minute": 10,
        "monthly_quota": 50,
        "has_api_access": True,
        "has_webhooks": False,
        "has_cdc_feed": False,
        "max_keys": 1,
    },
    PlanTier.BASIC: {
        "rate_limit_per_minute": 0,
        "monthly_quota": 1000,
        "has_api_access": False,  # BASIC is Web Portal Only
        "has_webhooks": False,
        "has_cdc_feed": False,
        "max_keys": 0,
    },
    PlanTier.PRO: {
        "rate_limit_per_minute": 120,
        "monthly_quota": 10000,
        "has_api_access": True,
        "has_webhooks": True,
        "has_cdc_feed": True,
        "max_keys": 5,
    },
    PlanTier.ENTERPRISE: {
        "rate_limit_per_minute": 600,
        "monthly_quota": None,  # Unlimited
        "has_api_access": True,
        "has_webhooks": True,
        "has_cdc_feed": True,
        "max_keys": 20,
    },
    PlanTier.PARTNER: {
        "rate_limit_per_minute": 1200,
        "monthly_quota": None,
        "has_api_access": True,
        "has_webhooks": True,
        "has_cdc_feed": True,
        "max_keys": 50,
    },
}


class ApiKeyRecord(BaseModel):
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
    user_id: UUID | None = None


class ApiKeyInfoResponse(BaseModel):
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


class UserRegisterRequest(BaseModel):
    email: str = Field(..., description="Business email address")
    password: str = Field(..., min_length=8, description="Password (minimum 8 characters)")
    full_name: str = Field(..., min_length=2, description="User full name")
    company_name: str | None = Field(default=None, description="Company name")
    marketing_opt_in: bool = Field(default=True, description="Opt-in to weekly market digest and product updates")
    preferred_language: str = Field(default="pl", description="Preferred communication language ('pl' or 'en')")


class UserLoginRequest(BaseModel):
    email: str = Field(..., description="User email address")
    password: str = Field(..., description="Account password")


class RefreshTokenRequest(BaseModel):
    refresh_token: str = Field(..., description="Long-lived refresh token")


class ForgotPasswordRequest(BaseModel):
    email: str = Field(..., description="User email address")


class ResetPasswordRequest(BaseModel):
    token: str = Field(..., description="Password reset token")
    new_password: str = Field(..., min_length=8, description="New password (minimum 8 characters)")


class UserProfileResponse(BaseModel):
    id: str
    email: str
    full_name: str
    company_name: str | None = None
    tier: str
    trial_ends_at: datetime | None = None
    exports_count: int = 0
    is_admin: bool = False
    marketing_opt_in: bool = True
    preferred_language: str = "pl"
    has_stripe_customer: bool = False
    featurebase_jwt: str | None = None
    created_at: datetime


class UpdateUserProfileRequest(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=100)
    company_name: str | None = Field(default=None, max_length=150)
    marketing_opt_in: bool | None = Field(default=None)
    preferred_language: str | None = Field(default=None, description="Preferred language ('pl' or 'en')")


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int = 900  # 15 minutes
    user: UserProfileResponse
    initial_api_key: str | None = None  # Returned only upon initial registration


class CreateUserApiKeyRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=100, description="Friendly label for the API key")


class UserApiKeyResponse(BaseModel):
    id: str
    name: str
    prefix: str
    tier: str
    rate_limit_per_minute: int
    monthly_quota: int | None = None
    is_active: bool
    created_at: datetime
    last_used_at: datetime | None = None
    raw_key: str | None = None  # Only populated once when newly created


class DashboardStatsResponse(BaseModel):
    new_companies_today: int
    active_companies_total: int
    api_requests_this_month: int
    api_quota_limit: int | None
    exports_used: int
    exports_limit: int
    active_webhooks_count: int
    tier: str


class ResetExportsRequest(BaseModel):
    email: str | None = Field(None, description="Email address of user to reset")
    user_id: UUID | None = Field(None, description="UUID of user to reset")


class ResetExportsResponse(BaseModel):
    message: str
    user_id: str
    email: str
    previous_exports_count: int
    new_exports_count: int
