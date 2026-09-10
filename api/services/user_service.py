"""
User Quota Management and Profile Business Services.
"""

from fastapi import HTTPException
from fastapi import status as http_status
from psycopg import AsyncConnection

from api.schemas.auth import ApiKeyRecord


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
    user_id = None
    if current_key.prefix == "dam_jwt_session":
        user_id = current_key.id
    else:
        async with db.cursor() as cur:
            await cur.execute("SELECT user_id FROM api_keys WHERE id = %(id)s;", {"id": current_key.id})
            row = await cur.fetchone()
            if row and row[0]:
                user_id = row[0]

    max_export_rows = 50  # Default fallback export batch size

    if user_id:
        async with db.cursor() as cur:
            await cur.execute("SELECT exports_count, tier FROM users WHERE id = %(id)s;", {"id": user_id})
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
