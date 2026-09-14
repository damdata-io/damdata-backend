"""
Stripe & Billing Subscriptions, Checkouts, Customer Portal, and Webhooks API Endpoints.
"""

import logging
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from psycopg import AsyncConnection

from api.config import get_settings
from api.database import get_db, get_db_context
from api.dependencies import get_current_user
from api.schemas.auth import TIER_CONFIG, PlanTier, UserProfileResponse
from api.schemas.billing import (
    CheckoutRequest,
    CheckoutResponse,
    PortalResponse,
    SimulateUpgradeRequest,
    SubscriptionStatusResponse,
)
from clients.stripe_client import stripe_client

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/billing", tags=["Billing & Subscriptions"])


def _resolve_frontend_url(request: Request) -> str | None:
    """
    Extracts origin from request header if present and matching configured CORS_ORIGINS.
    Allows seamless dev/staging/prod checkout return URLs.
    """
    origin = request.headers.get("origin") or request.headers.get("referer")
    if not origin:
        return None
    from urllib.parse import urlparse

    parsed = urlparse(origin)
    if not parsed.scheme or not parsed.netloc:
        return None
    origin_base = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
    allowed_origins = [o.rstrip("/") for o in get_settings().CORS_ORIGINS]
    if origin_base in allowed_origins:
        return origin_base
    return None


@router.post(
    "/checkout",
    response_model=CheckoutResponse,
    summary="Create Stripe hosted checkout session (Cards, Apple Pay, Google Pay)",
)
async def create_checkout_session(
    payload: CheckoutRequest,
    current_user: Annotated[UserProfileResponse, Depends(get_current_user)],
    db: Annotated[AsyncConnection, Depends(get_db)],
    request: Request,
) -> CheckoutResponse:
    """
    Generates a secure, hosted Stripe Checkout URL for Pro or Basic subscription.
    Supports Visa/Mastercard, Apple Pay, Google Pay, and Stripe Link.
    Enterprise plan requires a custom agreement (contact sales).
    """
    if payload.plan.upper() == "ENTERPRISE":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Enterprise plan requires a custom agreement. Please contact sales at contact@damdata.io.",
        )
    async with db.cursor() as cur:
        await cur.execute(
            "SELECT stripe_customer_id FROM users WHERE id = %(id)s;",
            {"id": current_user.id},
        )
        row = await cur.fetchone()

    customer_id = row[0] if row else None
    frontend_url = _resolve_frontend_url(request)

    try:
        checkout_url = await stripe_client.create_checkout_session(
            user_id=str(current_user.id),
            email=current_user.email,
            name=current_user.full_name,
            plan=payload.plan,
            interval=payload.interval,
            customer_id=customer_id,
            locale=payload.locale or "pl",
            frontend_url=frontend_url,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    return CheckoutResponse(checkout_url=checkout_url)


@router.get(
    "/portal",
    response_model=PortalResponse,
    summary="Get customer billing and invoice portal URL",
)
async def get_customer_portal(
    current_user: Annotated[UserProfileResponse, Depends(get_current_user)],
    db: Annotated[AsyncConnection, Depends(get_db)],
    request: Request,
) -> PortalResponse:
    """Returns Stripe Customer Portal URL for managing payment methods and downloading VAT invoices."""
    async with db.cursor() as cur:
        await cur.execute(
            "SELECT stripe_customer_id FROM users WHERE id = %(id)s;",
            {"id": current_user.id},
        )
        row = await cur.fetchone()

    customer_id = row[0] if row else None
    frontend_url = _resolve_frontend_url(request)
    return_url = f"{frontend_url}/dashboard/billing" if frontend_url else None

    portal_url = await stripe_client.create_customer_portal_session(customer_id=customer_id, return_url=return_url)
    return PortalResponse(portal_url=portal_url or "/dashboard/billing")


@router.get(
    "/status",
    response_model=SubscriptionStatusResponse,
    summary="Get current user subscription and rate limit status",
)
async def get_subscription_status(
    current_user: Annotated[UserProfileResponse, Depends(get_current_user)],
    db: Annotated[AsyncConnection, Depends(get_db)],
) -> SubscriptionStatusResponse:
    """Returns details about active plan tier, limits, trial duration, and Stripe IDs."""
    async with db.cursor() as cur:
        await cur.execute(
            "SELECT tier, trial_ends_at, stripe_customer_id, stripe_subscription_id FROM users WHERE id = %(id)s;",
            {"id": current_user.id},
        )
        row = await cur.fetchone()

    tier = PlanTier(row[0]) if row else PlanTier.TRIAL
    config = TIER_CONFIG.get(tier, TIER_CONFIG[PlanTier.TRIAL])

    trial_ends = row[1] if row else None
    now_utc = datetime.now(UTC)
    is_trial_active = tier == PlanTier.TRIAL and (
        trial_ends is None or (trial_ends.replace(tzinfo=UTC) if trial_ends.tzinfo is None else trial_ends) > now_utc
    )

    return SubscriptionStatusResponse(
        tier=tier,
        trial_ends_at=trial_ends,
        is_trial_active=is_trial_active,
        stripe_customer_id=row[2] if row else None,
        stripe_subscription_id=row[3] if row else None,
        rate_limit_per_minute=config["rate_limit_per_minute"],
        monthly_quota=config["monthly_quota"],
    )


@router.post(
    "/simulate-upgrade",
    summary="Simulate subscription tier upgrade (Sandbox / Dev Mode)",
)
async def simulate_subscription_upgrade(
    payload: SimulateUpgradeRequest,
    current_user: Annotated[UserProfileResponse, Depends(get_current_user)],
    db: Annotated[AsyncConnection, Depends(get_db)],
) -> dict[str, str]:
    """
    Instantly upgrades the user account and synchronizes API key limits.
    Useful for local testing, demoing features, and sandbox validation.
    Disabled in production environments to prevent unauthorized privilege escalation.
    """
    settings = get_settings()
    if settings.ENVIRONMENT.lower() not in ("development", "test", "local"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Simulate upgrade endpoint is disabled in production environments.",
        )

    target_tier = payload.plan
    config = TIER_CONFIG.get(target_tier, TIER_CONFIG[PlanTier.PRO])

    async with db.cursor() as cur:
        # 1. Update user tier
        await cur.execute(
            """
            UPDATE users
            SET tier = %(tier)s,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = %(id)s;
            """,
            {"tier": target_tier.value, "id": current_user.id},
        )

        # 2. Update user's API keys to match the new tier
        await cur.execute(
            """
            UPDATE api_keys
            SET tier = %(tier)s,
                rate_limit_per_minute = %(limit)s,
                monthly_quota = %(quota)s
            WHERE user_id = %(id)s;
            """,
            {
                "tier": target_tier.value,
                "limit": config["rate_limit_per_minute"],
                "quota": config["monthly_quota"],
                "id": current_user.id,
            },
        )
        await db.commit()

    logger.info("⚡ [Sandbox Billing] Upgraded user %s to tier %s", current_user.email, target_tier.value)
    return {
        "status": "success",
        "message": f"Successfully upgraded account to {target_tier.value}",
        "tier": target_tier.value,
    }


def _resolve_plan_tier(plan_str: str | None) -> PlanTier:
    """Resolves PlanTier from metadata string, supporting BASIC, PRO, and ENTERPRISE."""
    if not plan_str:
        return PlanTier.PRO
    normalized = plan_str.strip().upper()
    if "ENTERPRISE" in normalized:
        return PlanTier.ENTERPRISE
    if "BASIC" in normalized:
        return PlanTier.BASIC
    return PlanTier.PRO


@router.post(
    "/webhook/stripe",
    summary="Stripe Webhook Handler",
)
async def handle_stripe_webhook(
    request: Request,
    stripe_signature: Annotated[str | None, Header()] = None,
) -> dict[str, str]:
    """
    Receives and cryptographically verifies webhooks from Stripe.
    Processes checkout.session.completed, subscription lifecycle, and cancellations.
    """
    raw_body = await request.body()
    sig = stripe_signature or request.headers.get("Stripe-Signature")

    try:
        event = stripe_client.construct_webhook_event(raw_body, sig)
    except Exception as e:
        logger.warning("⚠️ [Stripe Webhook] Invalid signature / event decode: %s", e)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Webhook verification error: {e}",
        ) from e

    event_dict = event if isinstance(event, dict) else event.to_dict()
    event_type = event_dict.get("type", "")
    event_data = event_dict.get("data", {}).get("object", {})

    logger.info("🔔 [Stripe Webhook] Received event: %s", event_type)

    if event_type == "checkout.session.completed":
        user_id = event_data.get("client_reference_id") or event_data.get("metadata", {}).get("user_id")
        customer_id = event_data.get("customer")
        subscription_id = event_data.get("subscription")
        plan = event_data.get("metadata", {}).get("plan", "PRO").upper()
        customer_email = event_data.get("customer_email") or event_data.get("customer_details", {}).get("email")

        target_tier = _resolve_plan_tier(plan)
        config = TIER_CONFIG.get(target_tier, TIER_CONFIG[PlanTier.PRO])

        async with get_db_context() as db, db.cursor() as cur:
            if user_id:
                await cur.execute(
                    """
                    UPDATE users
                    SET tier = %(tier)s,
                        stripe_customer_id = %(cust_id)s,
                        stripe_subscription_id = %(sub_id)s,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %(id)s;
                    """,
                    {
                        "tier": target_tier.value,
                        "cust_id": customer_id,
                        "sub_id": subscription_id,
                        "id": user_id,
                    },
                )
                await cur.execute(
                    """
                    UPDATE api_keys
                    SET tier = %(tier)s,
                        rate_limit_per_minute = %(limit)s,
                        monthly_quota = %(quota)s
                    WHERE user_id = %(id)s;
                    """,
                    {
                        "tier": target_tier.value,
                        "limit": config["rate_limit_per_minute"],
                        "quota": config["monthly_quota"],
                        "id": user_id,
                    },
                )
            elif customer_email:
                await cur.execute(
                    """
                    UPDATE users
                    SET tier = %(tier)s,
                        stripe_customer_id = %(cust_id)s,
                        stripe_subscription_id = %(sub_id)s,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE email = %(email)s
                    RETURNING id;
                    """,
                    {
                        "tier": target_tier.value,
                        "cust_id": customer_id,
                        "sub_id": subscription_id,
                        "email": customer_email,
                    },
                )
                matched_user = await cur.fetchone()
                if matched_user:
                    await cur.execute(
                        """
                        UPDATE api_keys
                        SET tier = %(tier)s,
                            rate_limit_per_minute = %(limit)s,
                            monthly_quota = %(quota)s
                        WHERE user_id = %(id)s;
                        """,
                        {
                            "tier": target_tier.value,
                            "limit": config["rate_limit_per_minute"],
                            "quota": config["monthly_quota"],
                            "id": matched_user[0],
                        },
                    )
            await db.commit()
            logger.info(
                "✅ [Stripe Webhook] Activated %s via checkout session for %s",
                target_tier.value,
                user_id or customer_email,
            )

    elif event_type in ("customer.subscription.created", "customer.subscription.updated"):
        customer_id = event_data.get("customer")
        subscription_id = event_data.get("id")
        user_id = event_data.get("metadata", {}).get("user_id")
        sub_status = event_data.get("status")
        plan = event_data.get("metadata", {}).get("plan", "PRO").upper()

        if sub_status in ("active", "trialing"):
            target_tier = _resolve_plan_tier(plan)
            config = TIER_CONFIG.get(target_tier, TIER_CONFIG[PlanTier.PRO])

            async with get_db_context() as db, db.cursor() as cur:
                if user_id:
                    await cur.execute(
                        """
                        UPDATE users
                        SET tier = %(tier)s,
                            stripe_customer_id = %(cust_id)s,
                            stripe_subscription_id = %(sub_id)s,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE id = %(id)s;
                        """,
                        {
                            "tier": target_tier.value,
                            "cust_id": customer_id,
                            "sub_id": subscription_id,
                            "id": user_id,
                        },
                    )
                    await cur.execute(
                        """
                        UPDATE api_keys
                        SET tier = %(tier)s,
                            rate_limit_per_minute = %(limit)s,
                            monthly_quota = %(quota)s
                        WHERE user_id = %(id)s;
                        """,
                        {
                            "tier": target_tier.value,
                            "limit": config["rate_limit_per_minute"],
                            "quota": config["monthly_quota"],
                            "id": user_id,
                        },
                    )
                elif customer_id:
                    await cur.execute(
                        """
                        UPDATE users
                        SET tier = %(tier)s,
                            stripe_subscription_id = %(sub_id)s,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE stripe_customer_id = %(cust_id)s
                        RETURNING id;
                        """,
                        {
                            "tier": target_tier.value,
                            "sub_id": subscription_id,
                            "cust_id": customer_id,
                        },
                    )
                    matched_user = await cur.fetchone()
                    if matched_user:
                        await cur.execute(
                            """
                            UPDATE api_keys
                            SET tier = %(tier)s,
                                rate_limit_per_minute = %(limit)s,
                                monthly_quota = %(quota)s
                            WHERE user_id = %(id)s;
                            """,
                            {
                                "tier": target_tier.value,
                                "limit": config["rate_limit_per_minute"],
                                "quota": config["monthly_quota"],
                                "id": matched_user[0],
                            },
                        )
                await db.commit()
                logger.info(
                    "✅ [Stripe Webhook] Subscription %s status: %s -> Tier: %s",
                    subscription_id,
                    sub_status,
                    target_tier.value,
                )
        elif sub_status in ("canceled", "unpaid", "incomplete_expired"):
            basic_config = TIER_CONFIG[PlanTier.BASIC]
            async with get_db_context() as db, db.cursor() as cur:
                await cur.execute(
                    """
                    UPDATE users
                    SET tier = 'BASIC',
                        updated_at = CURRENT_TIMESTAMP
                    WHERE stripe_subscription_id = %(sub_id)s OR stripe_customer_id = %(cust_id)s
                    RETURNING id;
                    """,
                    {"sub_id": subscription_id, "cust_id": customer_id},
                )
                downgraded = await cur.fetchall()
                for (u_id,) in downgraded:
                    await cur.execute(
                        """
                        UPDATE api_keys
                        SET tier = 'BASIC',
                            rate_limit_per_minute = %(limit)s,
                            monthly_quota = %(quota)s
                        WHERE user_id = %(id)s;
                        """,
                        {
                            "limit": basic_config["rate_limit_per_minute"],
                            "quota": basic_config["monthly_quota"],
                            "id": u_id,
                        },
                    )
                await db.commit()
                logger.info(
                    "⚠️ [Stripe Webhook] Subscription %s status '%s'. Downgraded user & API keys to BASIC.",
                    subscription_id,
                    sub_status,
                )

    elif event_type == "customer.subscription.deleted":
        customer_id = event_data.get("customer")
        subscription_id = event_data.get("id")

        basic_config = TIER_CONFIG[PlanTier.BASIC]
        async with get_db_context() as db, db.cursor() as cur:
            await cur.execute(
                """
                UPDATE users
                SET tier = 'BASIC',
                    updated_at = CURRENT_TIMESTAMP
                WHERE stripe_subscription_id = %(sub_id)s OR stripe_customer_id = %(cust_id)s
                RETURNING id;
                """,
                {"sub_id": subscription_id, "cust_id": customer_id},
            )
            downgraded = await cur.fetchall()
            for (u_id,) in downgraded:
                await cur.execute(
                    """
                    UPDATE api_keys
                    SET tier = 'BASIC',
                        rate_limit_per_minute = %(limit)s,
                        monthly_quota = %(quota)s
                    WHERE user_id = %(id)s;
                    """,
                    {
                        "limit": basic_config["rate_limit_per_minute"],
                        "quota": basic_config["monthly_quota"],
                        "id": u_id,
                    },
                )
            await db.commit()
            logger.info(
                "⚠️ [Stripe Webhook] Subscription %s deleted/cancelled. Downgraded user & API keys to BASIC.",
                subscription_id,
            )

    return {"status": "success", "event": event_type}
