from uuid import UUID, uuid4

from fastapi import HTTPException
from fastapi import status as http_status
from psycopg import AsyncConnection

from api.schemas.auth import TIER_CONFIG, ApiKeyRecord, PlanTier
from api.security import generate_api_key


async def get_or_create_user_api_key(
    db: AsyncConnection,
    user_id: UUID,
    tier: PlanTier | str = PlanTier.PRO,
) -> UUID:
    """
    Returns an active API key ID belonging to the user.
    If no active API key exists (e.g. user never created one or revoked all keys),
    automatically generates and saves a default primary API key in PostgreSQL.
    """
    async with db.cursor() as cur:
        await cur.execute(
            "SELECT id FROM api_keys WHERE user_id = %(user_id)s AND is_active = TRUE ORDER BY created_at ASC LIMIT 1;",
            {"user_id": user_id},
        )
        row = await cur.fetchone()
        if row and row[0]:
            return row[0]

        tier_enum = PlanTier(tier) if isinstance(tier, str) else tier
        tier_info = TIER_CONFIG.get(tier_enum, {})
        rate_limit = tier_info.get("rate_limit_per_minute", 120)
        quota = tier_info.get("monthly_quota", 10000)

        raw_key, prefix, key_hash = generate_api_key("dam_live")
        key_id = uuid4()

        await cur.execute(
            """
            INSERT INTO api_keys (id, user_id, name, prefix, key_hash, tier, rate_limit_per_minute, monthly_quota, is_active)
            VALUES (%(id)s, %(user_id)s, 'Default Primary Key', %(prefix)s, %(key_hash)s, %(tier)s, %(rate_limit)s, %(quota)s, TRUE)
            RETURNING id;
            """,
            {
                "id": key_id,
                "user_id": user_id,
                "prefix": prefix,
                "key_hash": key_hash,
                "tier": tier_enum.value,
                "rate_limit": rate_limit,
                "quota": quota,
            },
        )
        created_row = await cur.fetchone()
        await db.commit()
        return created_row[0]


async def check_and_increment_export_quota(
    db: AsyncConnection,
    current_key: ApiKeyRecord,
    requested_limit: int | None = None,
) -> int:
    """
    Verifies user's monthly export quota against their active subscription tier.
    Increments users.exports_count atomically and returns the maximum permitted rows to export.
    Raises HTTP 403 Forbidden if the quota is exceeded.
    """
    user_id = current_key.user_id or (current_key.id if current_key.prefix == "dam_jwt_session" else None)
    if not user_id and current_key.prefix != "guest_preview":
        async with db.cursor() as cur:
            await cur.execute("SELECT user_id FROM api_keys WHERE id = %(id)s;", {"id": current_key.id})
            row = await cur.fetchone()
            if row and row[0]:
                user_id = row[0]

    max_export_rows = 50  # Default fallback export batch size

    if user_id:
        async with db.cursor() as cur:
            # SELECT ... FOR UPDATE acquires a row-level lock so that two concurrent
            # export requests cannot both read the same initial exports_count and
            # independently pass the quota check (TOCTOU race condition prevention).
            await cur.execute(
                "SELECT exports_count, tier FROM users WHERE id = %(id)s FOR UPDATE;",
                {"id": user_id},
            )
            user_row = await cur.fetchone()
            if user_row:
                exports_count, tier = user_row
                is_unlimited = tier in ("ENTERPRISE", "PARTNER")
                exports_limit = (
                    50 if tier == "TRIAL" else (1000 if tier == "BASIC" else (10000 if tier == "PRO" else 999999))
                )

                if not is_unlimited and exports_count >= exports_limit:
                    raise HTTPException(
                        status_code=http_status.HTTP_403_FORBIDDEN,
                        detail=(
                            f"Wykorzystano limit pobranych leadów w Twoim pakiecie ({exports_count}/{exports_limit}). "
                            "Przejdź do zakładki Subskrypcja, aby zwiększyć pakiet i pobierać kolejne paczki."
                        ),
                    )

                tier_max_single_batch = (
                    50 if tier == "TRIAL" else (1000 if tier == "BASIC" else (10000 if tier == "PRO" else 50000))
                )
                requested = (
                    requested_limit if (requested_limit is not None and requested_limit > 0) else tier_max_single_batch
                )

                if is_unlimited:
                    max_export_rows = min(requested, 50000)
                    await cur.execute(
                        "UPDATE users SET exports_count = exports_count + %(batch)s, updated_at = CURRENT_TIMESTAMP WHERE id = %(id)s;",
                        {"id": user_id, "batch": max_export_rows},
                    )
                else:
                    remaining_quota = max(0, exports_limit - exports_count)
                    max_export_rows = min(requested, remaining_quota, tier_max_single_batch)
                    await cur.execute(
                        "UPDATE users SET exports_count = LEAST(exports_count + %(batch)s, %(limit)s), updated_at = CURRENT_TIMESTAMP WHERE id = %(id)s;",
                        {"id": user_id, "batch": max_export_rows, "limit": exports_limit},
                    )
                await db.commit()
    else:
        max_export_rows = min(requested_limit or 50, 50)

    return max_export_rows
