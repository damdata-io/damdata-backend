"""
FastAPI Security and Authentication Dependencies.
"""

import secrets
from datetime import UTC, datetime
from uuid import UUID

from fastapi import Depends, HTTPException, Request, Response, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBasic, HTTPBasicCredentials, HTTPBearer
from fastapi.security.api_key import APIKeyHeader

from api.config import get_settings
from api.database import get_db_context
from api.limiter import rate_limiter
from api.schemas.auth import TIER_CONFIG, ApiKeyRecord, PlanTier, UserProfileResponse
from api.security import create_featurebase_jwt, decode_access_token, hash_api_key

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)
bearer_scheme = HTTPBearer(auto_error=False)
basic_auth_scheme = HTTPBasic(auto_error=False)


# ------------------------------------------------------------------------------
# 1. Strict Authentication Dependency (X-API-Key or Bearer JWT required)
# ------------------------------------------------------------------------------
async def verify_api_key(
    request: Request,
    response: Response,
    raw_key: str | None = Security(api_key_header),
    credentials: HTTPAuthorizationCredentials | None = Security(bearer_scheme),
) -> ApiKeyRecord:
    """
    Validates credentials provided either in 'X-API-Key' header OR 'Authorization: Bearer <token>':
    1. If X-API-Key is provided:
       - Hashes key with SHA-256 and retrieves record from PostgreSQL.
       - Rejects invalid or expired keys with 401 Unauthorized.
       - Enforces Plan Tier access (blocks BASIC tier from API with 403 Forbidden).
       - Applies sliding-window rate limiter per tier.
    2. If Bearer JWT is provided:
       - Decodes JWT access token and verifies active user session.
       - Applies sliding-window rate limiter per user tier.
    3. Rejects missing credentials with 401 Unauthorized.
    """
    # 1. Check X-API-Key header
    if raw_key:
        key_hash = hash_api_key(raw_key)

        async with get_db_context() as db, db.cursor() as cur:
            await cur.execute(
                """
                SELECT id, name, prefix, key_hash, tier, rate_limit_per_minute,
                       monthly_quota, is_active, expires_at, last_used_at, created_at, user_id
                FROM api_keys
                WHERE key_hash = %(key_hash)s;
                """,
                {"key_hash": key_hash},
            )
            row = await cur.fetchone()

        if not row:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid API key. Please check your credentials or generate a new key.",
            )

        key_record = ApiKeyRecord(
            id=row[0],
            name=row[1],
            prefix=row[2],
            key_hash=row[3],
            tier=PlanTier(row[4]),
            rate_limit_per_minute=row[5],
            monthly_quota=row[6],
            is_active=row[7],
            expires_at=row[8],
            last_used_at=row[9],
            created_at=row[10],
            user_id=row[11] if len(row) > 11 else None,
        )

        if not key_record.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="This API key has been revoked or deactivated.",
            )

        if key_record.expires_at and key_record.expires_at < datetime.now(UTC):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="This API key has expired. Please upgrade or renew your plan.",
            )

        tier_info = TIER_CONFIG.get(key_record.tier, {})
        if not tier_info.get("has_api_access", True) or key_record.tier == PlanTier.BASIC:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "API access is disabled for the BASIC tier. Programmatic REST API access is available "
                    "on PRO and ENTERPRISE plans. Please upgrade at https://damdata.pl/pricing."
                ),
            )

        is_allowed, limit, remaining, reset_epoch, retry_after = await rate_limiter.check_rate_limit(
            key_id=str(key_record.id),
            limit_per_minute=key_record.rate_limit_per_minute,
        )

        response.headers["X-RateLimit-Limit"] = str(limit)
        response.headers["X-RateLimit-Remaining"] = str(remaining)
        response.headers["X-RateLimit-Reset"] = str(reset_epoch)

        if not is_allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Rate limit exceeded. Your {key_record.tier.value} plan allows {limit} requests per minute.",
                headers={
                    "Retry-After": str(retry_after),
                    "X-RateLimit-Limit": str(limit),
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Reset": str(reset_epoch),
                },
            )

        now_utc = datetime.now(UTC)
        last_used = key_record.last_used_at
        should_update_last_used = (
            last_used is None
            or (now_utc - (last_used.replace(tzinfo=UTC) if last_used.tzinfo is None else last_used)).total_seconds()
            > 300
        )

        if should_update_last_used:
            try:
                async with get_db_context() as db, db.cursor() as cur:
                    await cur.execute(
                        """
                        UPDATE api_keys
                        SET last_used_at = CURRENT_TIMESTAMP
                        WHERE id = %(id)s
                          AND (last_used_at IS NULL OR last_used_at < CURRENT_TIMESTAMP - INTERVAL '5 minutes');
                        """,
                        {"id": key_record.id},
                    )
                    await db.commit()
            except Exception:
                pass

        return key_record

    # 2. Check Bearer JWT token
    if credentials and credentials.credentials:
        token = credentials.credentials
        payload = decode_access_token(token)
        if not payload or not payload.get("sub"):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired session token. Please log in again.",
                headers={"WWW-Authenticate": "Bearer"},
            )

        user_id = payload["sub"]
        async with get_db_context() as db, db.cursor() as cur:
            await cur.execute(
                """
                SELECT id, email, full_name, company_name, tier, trial_ends_at, exports_count, created_at, is_active
                FROM users
                WHERE id = %(id)s;
                """,
                {"id": user_id},
            )
            row = await cur.fetchone()

        if not row or not row[8]:  # is_active
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User account associated with this session token was not found or has been deactivated.",
                headers={"WWW-Authenticate": "Bearer"},
            )

        tier = PlanTier(row[4])
        tier_info = TIER_CONFIG.get(tier, {})
        rate_limit = tier_info.get("rate_limit_per_minute", 60)
        monthly_quota = tier_info.get("monthly_quota", 1000)

        is_allowed, limit, remaining, reset_epoch, retry_after = await rate_limiter.check_rate_limit(
            key_id=f"user_{user_id}",
            limit_per_minute=rate_limit,
        )
        response.headers["X-RateLimit-Limit"] = str(limit)
        response.headers["X-RateLimit-Remaining"] = str(remaining)
        response.headers["X-RateLimit-Reset"] = str(reset_epoch)

        if not is_allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Rate limit exceeded. Your {tier.value} plan allows {limit} requests per minute.",
                headers={"Retry-After": str(retry_after)},
            )

        return ApiKeyRecord(
            id=row[0],
            name=f"Web Session ({row[1]})",
            prefix="dam_jwt_session",
            key_hash="",
            tier=tier,
            rate_limit_per_minute=rate_limit,
            monthly_quota=monthly_quota,
            is_active=True,
            expires_at=None,
            last_used_at=datetime.now(UTC),
            created_at=row[7],
            user_id=row[0],
        )

    # 3. Neither header provided
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Missing X-API-Key or Authorization header. Please provide an 'X-API-Key' or 'Authorization: Bearer <token>' header.",
        headers={"WWW-Authenticate": "Bearer"},
    )


# ------------------------------------------------------------------------------
# 2. Public / Guest Optional Auth (Enables browsing all 49,500+ companies)
# ------------------------------------------------------------------------------
async def get_optional_auth_or_guest(
    request: Request,
    response: Response,
    raw_key: str | None = Security(api_key_header),
    credentials: HTTPAuthorizationCredentials | None = Security(bearer_scheme),
) -> ApiKeyRecord:
    """
    Returns authenticated user/key if present, or falls back to Guest preview access
    so visitors and trial users can explore all 49,500+ live companies in PostgreSQL.
    """
    if raw_key or (credentials and credentials.credentials):
        try:
            return await verify_api_key(request, response, raw_key, credentials)
        except HTTPException:
            # Fall back to guest preview if provided token or API key is invalid/expired
            pass

    # Guest access with client IP rate limiting
    client_ip = request.client.host if request.client else "anonymous_guest"
    is_allowed, limit, remaining, reset_epoch, retry_after = await rate_limiter.check_rate_limit(
        key_id=f"guest_{client_ip}",
        limit_per_minute=30,
    )
    response.headers["X-RateLimit-Limit"] = str(limit)
    response.headers["X-RateLimit-Remaining"] = str(remaining)
    response.headers["X-RateLimit-Reset"] = str(reset_epoch)

    return ApiKeyRecord(
        id=UUID("00000000-0000-0000-0000-000000000000"),
        name=f"Guest Explorer ({client_ip})",
        prefix="guest_preview",
        key_hash="",
        tier=PlanTier.TRIAL,
        rate_limit_per_minute=30,
        monthly_quota=100,
        is_active=True,
        expires_at=None,
        last_used_at=datetime.now(UTC),
        created_at=datetime.now(UTC),
    )


# Alias
verify_auth_token_or_api_key = verify_api_key


# ------------------------------------------------------------------------------
# 3. Web Session User Profile Dependency (Bearer)
# ------------------------------------------------------------------------------
async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Security(bearer_scheme),
) -> UserProfileResponse:
    """
    Validates JWT access token from 'Authorization: Bearer <token>' header.
    Returns authenticated user profile or raises 401 Unauthorized.
    """
    if not credentials or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated. Bearer token required.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = credentials.credentials
    payload = decode_access_token(token)
    if not payload or not payload.get("sub"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user_id = payload["sub"]

    async with get_db_context() as db, db.cursor() as cur:
        await cur.execute(
            """
            SELECT id, email, full_name, company_name, tier, trial_ends_at, exports_count, created_at, is_active, COALESCE(is_admin, FALSE), COALESCE(marketing_opt_in, TRUE), COALESCE(preferred_language, 'pl'), (stripe_customer_id IS NOT NULL AND stripe_customer_id != '')
            FROM users
            WHERE id = %(id)s;
            """,
            {"id": user_id},
        )
        row = await cur.fetchone()

    if not row or not row[8]:  # is_active
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account does not exist or has been deactivated.",
        )

    fb_jwt = create_featurebase_jwt(
        user_id=row[0],
        email=row[1],
        name=row[2],
        custom_fields={"tier": row[4], "company": row[3]},
    )

    return UserProfileResponse(
        id=str(row[0]),
        email=row[1],
        full_name=row[2],
        company_name=row[3],
        tier=row[4],
        trial_ends_at=row[5],
        exports_count=row[6],
        is_admin=bool(row[9]),
        marketing_opt_in=bool(row[10]),
        preferred_language=str(row[11]),
        has_stripe_customer=bool(row[12]),
        featurebase_jwt=fb_jwt,
        created_at=row[7],
    )


async def get_optional_current_user(
    credentials: HTTPAuthorizationCredentials | None = Security(bearer_scheme),
) -> UserProfileResponse | None:
    """Optional user authentication returning profile if logged in or None."""
    if not credentials or not credentials.credentials:
        return None
    try:
        return await get_current_user(credentials)
    except HTTPException:
        return None


async def require_admin(
    current_user: UserProfileResponse = Depends(get_current_user),
) -> UserProfileResponse:
    """Restricts endpoint strictly to system administrators / helpdesk staff."""
    if not current_user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access restricted. Administrator privileges required.",
        )
    return current_user


async def verify_docs_basic_auth(
    credentials: HTTPBasicCredentials | None = Security(basic_auth_scheme),
) -> str:
    """
    HTTP Basic Authentication dependency to protect internal/admin API documentation
    (/internal/docs, /admin/docs, /internal/openapi.json, /admin/openapi.json).
    Uses constant-time comparison to prevent timing attack vulnerabilities.
    """
    settings = get_settings()
    if not credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Admin authentication required to access internal API documentation.",
            headers={"WWW-Authenticate": 'Basic realm="DamData Internal API Documentation"'},
        )

    is_correct_username = secrets.compare_digest(credentials.username, settings.DOCS_ADMIN_USER)
    is_correct_password = secrets.compare_digest(credentials.password, settings.DOCS_ADMIN_PASSWORD)

    if not (is_correct_username and is_correct_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid administrator credentials.",
            headers={"WWW-Authenticate": 'Basic realm="DamData Internal API Documentation"'},
        )

    return credentials.username
