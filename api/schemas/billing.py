"""
Pydantic Schemas for Billing, Subscriptions, Checkouts, and Invoicing.
"""

from datetime import datetime

from pydantic import BaseModel, Field

from api.schemas.auth import PlanTier


class CheckoutRequest(BaseModel):
    """Request payload to initiate a checkout session."""

    plan: str = Field(default="PRO", description="Target plan tier: BASIC or PRO (Enterprise requires direct contract)")
    interval: str = Field(default="monthly", description="Billing interval: monthly or yearly")
    locale: str = Field(default="pl", description="User preferred locale for Stripe checkout interface (pl or en)")


class CheckoutResponse(BaseModel):
    """Response containing the Stripe hosted checkout URL."""

    checkout_url: str


class PortalResponse(BaseModel):
    """Response containing customer billing portal URL."""

    portal_url: str


class SubscriptionStatusResponse(BaseModel):
    """Current subscription and billing status."""

    tier: PlanTier
    trial_ends_at: datetime | None = None
    is_trial_active: bool = False
    stripe_customer_id: str | None = None
    stripe_subscription_id: str | None = None
    rate_limit_per_minute: int
    monthly_quota: int


class SimulateUpgradeRequest(BaseModel):
    """Payload for local sandbox simulation of subscription upgrades."""

    plan: PlanTier
