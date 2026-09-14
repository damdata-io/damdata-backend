"""
User Dashboard Management Endpoints: API Keys, Webhooks, Usage Metrics, and Quotas.
"""

import hashlib
from datetime import UTC, datetime
from uuid import UUID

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
from api.services.user_service import get_or_create_user_api_key
from api.services.webhook_service import (
    delete_webhook,
    list_webhooks,
    register_webhook,
    send_webhook_http,
    test_webhook_delivery,
)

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

        # Count active webhooks belonging to user directly or through their API keys
        await cur.execute(
            """
            SELECT COUNT(w.id)
            FROM webhooks w
            WHERE (w.user_id = %(user_id)s OR w.api_key_id IN (SELECT id FROM api_keys WHERE user_id = %(user_id)s))
              AND w.is_active = TRUE;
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

    # Check active key count limit
    async with db.cursor() as cur:
        await cur.execute(
            "SELECT COUNT(*) FROM api_keys WHERE user_id = %(user_id)s AND is_active = TRUE;",
            {"user_id": current_user.id},
        )
        count = (await cur.fetchone())[0]

        max_allowed = tier_info.get("max_keys", 1)
        if count >= max_allowed:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"You have reached the maximum allowed active API keys ({max_allowed}) for your {current_user.tier} plan.",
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
    return await list_webhooks(db=db, user_id=current_user.id)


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

    api_key_id = await get_or_create_user_api_key(db, user_id=current_user.id, tier=current_user.tier)
    return await register_webhook(
        api_key_id=api_key_id,
        request=payload,
        db=db,
        user_id=current_user.id,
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
    deleted = await delete_webhook(webhook_id=webhook_id, db=db, user_id=current_user.id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Webhook not found.")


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
    return await test_webhook_delivery(webhook_id=webhook_id, db=db, user_id=current_user.id)


@router.post(
    "/webhook/test",
    response_model=WebhookTestResponse,
    summary="Trigger Direct Test Webhook Ping",
    description="Dispatches a test event ping to an arbitrary target URL directly with HMAC-SHA256 signature. Strictly protected against SSRF.",
)
async def test_direct_webhook(
    payload: DirectWebhookTestRequest,
    current_user: UserProfileResponse = Depends(get_current_user),
    db=Depends(get_db),
) -> WebhookTestResponse:
    target_url = validate_safe_webhook_url(str(payload.webhook_url))

    # Resolve signing secret:
    # 1. Explicit secret in payload
    # 2. Secret of a matching registered webhook for this URL and user
    # 3. Secret of any registered webhook belonging to this user
    # 4. Deterministic fallback secret derived from user ID
    secret = payload.secret.strip() if payload.secret else None
    if not secret and db:
        try:
            async with db.cursor() as cur:
                await cur.execute(
                    """
                    SELECT secret FROM webhooks
                    WHERE url = %(url)s
                      AND (user_id = %(user_id)s OR api_key_id IN (SELECT id FROM api_keys WHERE user_id = %(user_id)s))
                    LIMIT 1;
                    """,
                    {"url": target_url, "user_id": current_user.id},
                )
                row = await cur.fetchone()
                if row:
                    secret = row[0]
                else:
                    await cur.execute(
                        """
                        SELECT secret FROM webhooks
                        WHERE user_id = %(user_id)s OR api_key_id IN (SELECT id FROM api_keys WHERE user_id = %(user_id)s)
                        ORDER BY created_at DESC
                        LIMIT 1;
                        """,
                        {"user_id": current_user.id},
                    )
                    any_row = await cur.fetchone()
                    if any_row:
                        secret = any_row[0]
        except Exception:
            pass

    if not secret:
        secret = f"whsec_{hashlib.sha256(str(current_user.id).encode()).hexdigest()[:32]}"

    ping_payload = {
        "event": "test.ping",
        "timestamp": datetime.now(UTC).isoformat(),
        "data": {
            "message": "DamData Webhook delivery test from customer dashboard",
            "user_id": str(current_user.id),
            "status": "operational",
        },
    }

    success, code, body, latency = await send_webhook_http(
        url=target_url,
        secret=secret,
        event_type="test.ping",
        payload=ping_payload,
    )

    msg = f"Webhook responded with HTTP {code}" if code else f"Failed to reach webhook URL: {body}"
    return WebhookTestResponse(
        success=success,
        status_code=code,
        response_time_ms=latency,
        message=msg,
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
