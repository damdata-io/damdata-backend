"""
FastAPI Security and Authentication Dependencies.
"""

from datetime import UTC, datetime

from fastapi import HTTPException, Request, Response, Security, status
from fastapi.security.api_key import APIKeyHeader

from api.database import get_db_context
from api.limiter import rate_limiter
from api.schemas.auth import TIER_CONFIG, ApiKeyRecord, PlanTier
from api.security import hash_api_key

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


async def verify_api_key(
    request: Request,
    response: Response,
    raw_key: str | None = Security(api_key_header),
) -> ApiKeyRecord:
    """
    Validates API key provided in X-API-Key header:
    1. Rejects missing or empty keys with 401 Unauthorized.
    2. Hashes key with SHA-256 and retrieves record from PostgreSQL.
    3. Rejects invalid or expired keys with 401 Unauthorized.
    4. Enforces Plan Tier access (blocks BASIC tier from API with 403 Forbidden).
    5. Applies sliding-window rate limiter per tier, setting X-RateLimit-* headers.
    6. Rejects quota overflow with 429 Too Many Requests and Retry-After header.
    7. Updates last_used_at timestamp.
    """
    # 1. Check if header is present
    if not raw_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-API-Key header. Please provide your API key in the 'X-API-Key' header.",
        )

    # 2. Hash and lookup key in PostgreSQL
    key_hash = hash_api_key(raw_key)

    async with get_db_context() as db, db.cursor() as cur:
        await cur.execute(
            """
                SELECT id, name, prefix, key_hash, tier, rate_limit_per_minute,
                       monthly_quota, is_active, expires_at, last_used_at, created_at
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
    )

    # 3. Check active state and expiration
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

    # 4. Check Plan Tier API access policy
    tier_info = TIER_CONFIG.get(key_record.tier, {})
    if not tier_info.get("has_api_access", True) or key_record.tier == PlanTier.BASIC:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "API access is disabled for the BASIC tier. Programmatic REST API access is available "
                "on PRO and ENTERPRISE plans. Please upgrade at https://damdata.pl/pricing."
            ),
        )

    # 5. Sliding-window rate limit evaluation
    is_allowed, limit, remaining, reset_epoch, retry_after = await rate_limiter.check_rate_limit(
        key_id=str(key_record.id),
        limit_per_minute=key_record.rate_limit_per_minute,
    )

    # Attach standard RFC rate-limit headers to response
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

    # 6. Update last_used_at timestamp in background/db
    try:
        async with get_db_context() as db, db.cursor() as cur:
            await cur.execute(
                "UPDATE api_keys SET last_used_at = CURRENT_TIMESTAMP WHERE id = %(id)s;",
                {"id": key_record.id},
            )
            await db.commit()
    except Exception:
        # Non-critical, do not fail request if tracking write fails
        pass

    return key_record
