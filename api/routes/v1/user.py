"""
User Dashboard Management Endpoints: API Keys, Webhooks, Usage Metrics, and Quotas.
"""

import secrets
import time
from datetime import UTC, datetime
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, status

from api.database import get_db
from api.dependencies import get_current_user
from api.schemas.auth import (
    TIER_CONFIG,
    CreateUserApiKeyRequest,
    DashboardStatsResponse,
    PlanTier,
    ResetExportsRequest,
    ResetExportsResponse,
    UserApiKeyResponse,
    UserProfileResponse,
)
from api.schemas.webhook import (
    DirectWebhookTestRequest,
    WebhookCreateRequest,
    WebhookResponse,
    WebhookTestResponse,
)
from api.security import generate_api_key, validate_safe_webhook_url

router = APIRouter(prefix="/user", tags=["User Dashboard"])


# ------------------------------------------------------------------------------
# 1. Dashboard Overview Metrics
# ------------------------------------------------------------------------------
@router.get(
    "/stats",
    response_model=DashboardStatsResponse,
    summary="Get Dashboard Statistics",
    description="Returns high-level statistics for the customer dashboard.",
)
async def get_dashboard_stats(
    current_user: UserProfileResponse = Depends(get_current_user),
    db=Depends(get_db),
) -> DashboardStatsResponse:
    async with db.cursor() as cur:
        # Total active companies
        await cur.execute("SELECT COUNT(*) FROM companies WHERE status = 'ACTIVE';")
        total_companies = (await cur.fetchone())[0]

        # New companies registered today, last 24h, or latest ingestion batch
        await cur.execute(
            """
            SELECT COUNT(*) FROM companies
            WHERE registration_date >= CURRENT_DATE
               OR created_at >= NOW() - INTERVAL '24 hours';
            """
        )
        today_companies = (await cur.fetchone())[0]

        # If 0 (e.g. over weekends or early morning before registry sync), show latest active batch
        if today_companies == 0:
            await cur.execute(
                """
                SELECT COUNT(*) FROM companies
                WHERE registration_date = (SELECT MAX(registration_date) FROM companies);
                """
            )
            latest_row = await cur.fetchone()
            today_companies = latest_row[0] if latest_row and latest_row[0] else 0

        # Count API requests for user's keys this month
        await cur.execute(
            """
            SELECT COUNT(l.id)
            FROM api_usage_logs l
            JOIN api_keys k ON k.id = l.api_key_id
            WHERE k.user_id = %(user_id)s
              AND l.created_at >= date_trunc('month', CURRENT_TIMESTAMP);
            """,
            {"user_id": current_user.id},
        )
        req_count = (await cur.fetchone())[0]

        # Count active webhooks
        await cur.execute(
            """
            SELECT COUNT(w.id)
            FROM webhooks w
            JOIN api_keys k ON k.id = w.api_key_id
            WHERE k.user_id = %(user_id)s AND w.is_active = TRUE;
            """,
            {"user_id": current_user.id},
        )
        webhooks_count = (await cur.fetchone())[0]

        # Fetch fresh exports_count and tier directly from users table
        await cur.execute("SELECT exports_count, tier FROM users WHERE id = %(user_id)s;", {"user_id": current_user.id})
        user_db_row = await cur.fetchone()
        user_exports_count = user_db_row[0] if user_db_row else current_user.exports_count
        user_tier = user_db_row[1] if user_db_row else current_user.tier

    tier_enum = PlanTier(user_tier) if user_tier in PlanTier._value2member_map_ else PlanTier.TRIAL
    tier_info = TIER_CONFIG.get(tier_enum, {})
    monthly_quota = tier_info.get("monthly_quota", 50)
    exports_limit = (
        50 if user_tier == "TRIAL" else (1000 if user_tier == "BASIC" else (10000 if user_tier == "PRO" else 999999))
    )

    return DashboardStatsResponse(
        new_companies_today=today_companies,
        active_companies_total=total_companies,
        api_requests_this_month=req_count,
        api_quota_limit=monthly_quota,
        exports_used=user_exports_count,
        exports_limit=exports_limit,
        active_webhooks_count=webhooks_count,
        tier=user_tier,
    )


# ------------------------------------------------------------------------------
# 2. User API Keys Management
# ------------------------------------------------------------------------------
@router.get(
    "/keys",
    response_model=list[UserApiKeyResponse],
    summary="List User API Keys",
    description="Returns all API keys belonging to the authenticated user.",
)
async def list_user_api_keys(
    current_user: UserProfileResponse = Depends(get_current_user),
    db=Depends(get_db),
) -> list[UserApiKeyResponse]:
    async with db.cursor() as cur:
        await cur.execute(
            """
            SELECT id, name, prefix, tier, rate_limit_per_minute, monthly_quota, is_active, created_at, last_used_at
            FROM api_keys
            WHERE user_id = %(user_id)s
            ORDER BY created_at DESC;
            """,
            {"user_id": current_user.id},
        )
        rows = await cur.fetchall()

    return [
        UserApiKeyResponse(
            id=str(r[0]),
            name=r[1],
            prefix=r[2],
            tier=r[3],
            rate_limit_per_minute=r[4],
            monthly_quota=r[5],
            is_active=r[6],
            created_at=r[7],
            last_used_at=r[8],
        )
        for r in rows
    ]


@router.post(
    "/keys",
    response_model=UserApiKeyResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create New API Key",
    description="Generates a new API key. The raw secret is returned ONCE in this response.",
)
async def create_user_api_key(
    payload: CreateUserApiKeyRequest,
    current_user: UserProfileResponse = Depends(get_current_user),
    db=Depends(get_db),
) -> UserApiKeyResponse:
    tier_enum = PlanTier(current_user.tier) if current_user.tier in PlanTier._value2member_map_ else PlanTier.TRIAL
    tier_info = TIER_CONFIG.get(tier_enum, {})

    if not tier_info.get("has_api_access", True) or current_user.tier == "BASIC":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="API key generation is disabled for the BASIC tier. Please upgrade to PRO.",
        )

    # Check key count limit
    async with db.cursor() as cur:
        await cur.execute("SELECT COUNT(*) FROM api_keys WHERE user_id = %(user_id)s;", {"user_id": current_user.id})
        count = (await cur.fetchone())[0]

        max_allowed = tier_info.get("max_keys", 1)
        if count >= max_allowed:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"You have reached the maximum allowed API keys ({max_allowed}) for your {current_user.tier} plan.",
            )

        raw_key, prefix, key_hash = generate_api_key("dam_live")
        rate_limit = tier_info.get("rate_limit_per_minute", 120)
        quota = tier_info.get("monthly_quota", 5000)

        await cur.execute(
            """
            INSERT INTO api_keys (user_id, name, prefix, key_hash, tier, rate_limit_per_minute, monthly_quota)
            VALUES (%(user_id)s, %(name)s, %(prefix)s, %(key_hash)s, %(tier)s, %(rate_limit)s, %(quota)s)
            RETURNING id, name, prefix, tier, rate_limit_per_minute, monthly_quota, is_active, created_at;
            """,
            {
                "user_id": current_user.id,
                "name": payload.name.strip(),
                "prefix": prefix,
                "key_hash": key_hash,
                "tier": current_user.tier,
                "rate_limit": rate_limit,
                "quota": quota,
            },
        )
        row = await cur.fetchone()
        await db.commit()

    return UserApiKeyResponse(
        id=str(row[0]),
        name=row[1],
        prefix=row[2],
        tier=row[3],
        rate_limit_per_minute=row[4],
        monthly_quota=row[5],
        is_active=row[6],
        created_at=row[7],
        raw_key=raw_key,
    )


@router.delete(
    "/keys/{key_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke API Key",
)
async def revoke_user_api_key(
    key_id: UUID,
    current_user: UserProfileResponse = Depends(get_current_user),
    db=Depends(get_db),
):
    async with db.cursor() as cur:
        await cur.execute(
            "DELETE FROM api_keys WHERE id = %(id)s AND user_id = %(user_id)s;",
            {"id": key_id, "user_id": current_user.id},
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="API key not found.")
        await db.commit()


# ------------------------------------------------------------------------------
# 3. User Webhooks Management
# ------------------------------------------------------------------------------
@router.get(
    "/webhooks",
    response_model=list[WebhookResponse],
    summary="List User Webhook Subscriptions",
)
async def list_user_webhooks(
    current_user: UserProfileResponse = Depends(get_current_user),
    db=Depends(get_db),
) -> list[WebhookResponse]:
    async with db.cursor() as cur:
        await cur.execute(
            """
            SELECT w.id, w.api_key_id, w.name, w.url, w.events, w.filter_pkd, w.filter_voivodeship, w.is_active, w.created_at, w.updated_at
            FROM webhooks w
            JOIN api_keys k ON k.id = w.api_key_id
            WHERE k.user_id = %(user_id)s
            ORDER BY w.created_at DESC;
            """,
            {"user_id": current_user.id},
        )
        rows = await cur.fetchall()

    return [
        WebhookResponse(
            id=r[0],
            api_key_id=r[1],
            name=r[2],
            url=r[3],
            events=r[4],
            filter_pkd=r[5],
            filter_voivodeship=r[6],
            is_active=r[7],
            created_at=r[8],
            updated_at=r[9],
        )
        for r in rows
    ]


@router.post(
    "/webhooks",
    response_model=WebhookResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register Webhook Endpoint",
)
async def create_user_webhook(
    payload: WebhookCreateRequest,
    current_user: UserProfileResponse = Depends(get_current_user),
    db=Depends(get_db),
) -> WebhookResponse:
    if current_user.tier in ("TRIAL", "BASIC"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Real-time Webhook dispatch requires a PRO or ENTERPRISE plan. Please upgrade at /dashboard/billing.",
        )

    # Get primary API key of user
    async with db.cursor() as cur:
        await cur.execute(
            "SELECT id FROM api_keys WHERE user_id = %(user_id)s AND is_active = TRUE ORDER BY created_at ASC LIMIT 1;",
            {"user_id": current_user.id},
        )
        key_row = await cur.fetchone()
        if not key_row:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="No active API key found for this user."
            )

        api_key_id = key_row[0]
        validated_url = validate_safe_webhook_url(str(payload.url))
        secret = secrets.token_hex(24)

        await cur.execute(
            """
            INSERT INTO webhooks (api_key_id, name, url, secret, events, filter_pkd, filter_voivodeship)
            VALUES (%(api_key_id)s, %(name)s, %(url)s, %(secret)s, %(events)s, %(filter_pkd)s, %(filter_voivodeship)s)
            RETURNING id, api_key_id, name, url, secret, events, filter_pkd, filter_voivodeship, is_active, created_at, updated_at;
            """,
            {
                "api_key_id": api_key_id,
                "name": payload.name,
                "url": validated_url,
                "secret": secret,
                "events": payload.events,
                "filter_pkd": payload.filter_pkd,
                "filter_voivodeship": payload.filter_voivodeship,
            },
        )
        row = await cur.fetchone()
        await db.commit()

    return WebhookResponse(
        id=row[0],
        api_key_id=row[1],
        name=row[2],
        url=row[3],
        secret=row[4],
        events=row[5],
        filter_pkd=row[6],
        filter_voivodeship=row[7],
        is_active=row[8],
        created_at=row[9],
        updated_at=row[10],
    )


@router.delete(
    "/webhooks/{webhook_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete Webhook Subscription",
)
async def delete_user_webhook(
    webhook_id: UUID,
    current_user: UserProfileResponse = Depends(get_current_user),
    db=Depends(get_db),
):
    async with db.cursor() as cur:
        await cur.execute(
            """
            DELETE FROM webhooks
            WHERE id = %(id)s
              AND api_key_id IN (SELECT id FROM api_keys WHERE user_id = %(user_id)s);
            """,
            {"id": webhook_id, "user_id": current_user.id},
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Webhook not found.")
        await db.commit()


@router.post(
    "/webhooks/{webhook_id}/test",
    response_model=WebhookTestResponse,
    summary="Trigger Test Webhook Ping",
)
async def test_user_webhook(
    webhook_id: UUID,
    current_user: UserProfileResponse = Depends(get_current_user),
    db=Depends(get_db),
) -> WebhookTestResponse:
    async with db.cursor() as cur:
        await cur.execute(
            """
            SELECT id, url, secret
            FROM webhooks
            WHERE id = %(id)s
              AND api_key_id IN (SELECT id FROM api_keys WHERE user_id = %(user_id)s);
            """,
            {"id": webhook_id, "user_id": current_user.id},
        )
        row = await cur.fetchone()
        if not row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Webhook not found.")

        wh_id, url, secret = row

    validate_safe_webhook_url(url)

    payload = {
        "event": "test.ping",
        "timestamp": datetime.now(UTC).isoformat(),
        "data": {
            "message": "DamData Webhook delivery test from customer dashboard",
            "user_id": current_user.id,
            "status": "operational",
        },
    }

    start_time = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
            resp = await client.post(url, json=payload, headers={"User-Agent": "DamData-Webhook-Dispatcher/1.0"})
            duration_ms = round((time.monotonic() - start_time) * 1000, 2)
            success = resp.status_code < 400
            return WebhookTestResponse(
                success=success,
                status_code=resp.status_code,
                response_time_ms=duration_ms,
                message=f"Webhook responded with HTTP {resp.status_code}",
            )
    except Exception as e:
        duration_ms = round((time.monotonic() - start_time) * 1000, 2)
        return WebhookTestResponse(
            success=False,
            status_code=None,
            response_time_ms=duration_ms,
            message=f"Failed to reach webhook URL: {str(e)}",
        )


@router.post(
    "/webhook/test",
    response_model=WebhookTestResponse,
    summary="Trigger Direct Test Webhook Ping",
    description="Dispatches a test event ping to an arbitrary target URL directly. Strictly protected against SSRF.",
)
async def test_direct_webhook(
    payload: DirectWebhookTestRequest,
    current_user: UserProfileResponse = Depends(get_current_user),
) -> WebhookTestResponse:
    target_url = validate_safe_webhook_url(str(payload.webhook_url))

    ping_payload = {
        "event": "test.ping",
        "timestamp": datetime.now(UTC).isoformat(),
        "data": {
            "message": "DamData Webhook delivery test from customer dashboard",
            "user_id": current_user.id,
            "status": "operational",
        },
    }

    start_time = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
            resp = await client.post(
                target_url,
                json=ping_payload,
                headers={"User-Agent": "DamData-Webhook-Dispatcher/1.0"},
            )
            duration_ms = round((time.monotonic() - start_time) * 1000, 2)
            success = resp.status_code < 400
            return WebhookTestResponse(
                success=success,
                status_code=resp.status_code,
                response_time_ms=duration_ms,
                message=f"Webhook responded with HTTP {resp.status_code}",
            )
    except Exception as e:
        duration_ms = round((time.monotonic() - start_time) * 1000, 2)
        return WebhookTestResponse(
            success=False,
            status_code=None,
            response_time_ms=duration_ms,
            message=f"Failed to reach webhook URL: {str(e)}",
        )


@router.post(
    "/reset-exports",
    response_model=ResetExportsResponse,
    summary="Reset User Lead Exports Quota (Admin Only)",
    description="Resets the exports_count counter for a specified user by email or user_id (defaults to current admin if omitted). Requires administrator privileges.",
)
async def reset_user_exports(
    body: ResetExportsRequest | None = None,
    current_user: UserProfileResponse = Depends(get_current_user),
    db=Depends(get_db),
) -> ResetExportsResponse:
    """Resets exports_count for target user (admin only)."""
    if not current_user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tylko administrator może resetować liczniki zużycia pakietów.",
        )

    target_user_id = body.user_id if body else None
    target_email = body.email.strip().lower() if body and body.email else None

    async with db.cursor() as cur:
        if target_email:
            await cur.execute(
                "SELECT id, email, exports_count FROM users WHERE LOWER(email) = %(email)s;",
                {"email": target_email},
            )
            row = await cur.fetchone()
            if not row:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Nie znaleziono użytkownika o adresie: {target_email}",
                )
            user_to_reset, resolved_email, prev_count = row
        elif target_user_id:
            await cur.execute(
                "SELECT id, email, exports_count FROM users WHERE id = %(id)s;",
                {"id": target_user_id},
            )
            row = await cur.fetchone()
            if not row:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Nie znaleziono użytkownika o ID: {target_user_id}",
                )
            user_to_reset, resolved_email, prev_count = row
        else:
            user_to_reset = current_user.id
            resolved_email = current_user.email
            await cur.execute("SELECT exports_count FROM users WHERE id = %(id)s;", {"id": current_user.id})
            r = await cur.fetchone()
            prev_count = r[0] if r else 0

        await cur.execute(
            "UPDATE users SET exports_count = 0, updated_at = CURRENT_TIMESTAMP WHERE id = %(user_id)s;",
            {"user_id": user_to_reset},
        )
        await db.commit()

    return ResetExportsResponse(
        message=f"Pomyślnie zresetowano licznik eksportów dla użytkownika {resolved_email}",
        user_id=str(user_to_reset),
        email=resolved_email,
        previous_exports_count=prev_count,
        new_exports_count=0,
    )
