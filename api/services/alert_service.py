"""
Business logic and PostgreSQL queries for Saved Searches & Lead Alerts.
"""

import json
import logging
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from psycopg import AsyncConnection, sql

from api.schemas.alerts import (
    LeadAlertCreate,
    LeadAlertFilters,
    LeadAlertListResponse,
    LeadAlertResponse,
    LeadAlertUpdate,
)
from api.services.company_service import CompanyFilterParams, search_companies
from clients.email_client import email_service

logger = logging.getLogger("damdata.alerts")

ALERT_TIER_LIMITS: dict[str, int] = {
    "TRIAL": 1,
    "BASIC": 3,
    "PRO": 10,
    "ENTERPRISE": 999,
}


def get_tier_alert_limit(tier: str) -> int:
    """Returns maximum active alerts allowed for given tier."""
    return ALERT_TIER_LIMITS.get(tier.upper(), 1)


async def list_user_alerts(
    user_id: UUID,
    tier: str,
    db: AsyncConnection,
) -> LeadAlertListResponse:
    """Retrieves all alerts configured by the user."""
    async with db.cursor() as cur:
        await cur.execute(
            """
            SELECT id, user_id, name, filters, frequency, is_active,
                   last_sent_at, last_lead_count, created_at, updated_at
            FROM user_lead_alerts
            WHERE user_id = %(user_id)s
            ORDER BY created_at DESC;
            """,
            {"user_id": user_id},
        )
        rows = await cur.fetchall()

    items = []
    active_count = 0
    for row in rows:
        alert_id, u_id, name, filters_json, freq, is_active, last_sent, last_count, created, updated = row
        if is_active:
            active_count += 1

        filters_dict = filters_json if isinstance(filters_json, dict) else json.loads(filters_json or "{}")
        items.append(
            LeadAlertResponse(
                id=alert_id,
                user_id=u_id,
                name=name,
                filters=LeadAlertFilters(**filters_dict),
                frequency=freq,
                is_active=is_active,
                last_sent_at=last_sent,
                last_lead_count=last_count or 0,
                created_at=created,
                updated_at=updated,
            )
        )

    limit = get_tier_alert_limit(tier)
    return LeadAlertListResponse(
        items=items,
        active_count=active_count,
        limit=limit,
        tier=tier,
    )


async def create_user_alert(
    user_id: UUID,
    tier: str,
    payload: LeadAlertCreate,
    db: AsyncConnection,
) -> LeadAlertResponse:
    """Creates a new lead alert after validating tier limit."""
    limit = get_tier_alert_limit(tier)

    async with db.cursor() as cur:
        await cur.execute(
            "SELECT COUNT(*) FROM user_lead_alerts WHERE user_id = %(user_id)s AND is_active = TRUE;",
            {"user_id": user_id},
        )
        count_row = await cur.fetchone()
        active_count = count_row[0] if count_row else 0

        if active_count >= limit:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"Osiągnięto limit aktywnych alertów w Twoim pakiecie ({active_count}/{limit}). "
                    "Zwiększ pakiet do Pro lub Enterprise, aby włączyć więcej równoczesnych filtrów sprzedaży."
                ),
            )

        filters_dict = payload.filters.model_dump(exclude_none=True)
        await cur.execute(
            """
            INSERT INTO user_lead_alerts (user_id, name, filters, frequency, is_active)
            VALUES (%(user_id)s, %(name)s, %(filters)s::jsonb, %(frequency)s, TRUE)
            RETURNING id, user_id, name, filters, frequency, is_active,
                      last_sent_at, last_lead_count, created_at, updated_at;
            """,
            {
                "user_id": user_id,
                "name": payload.name.strip(),
                "filters": json.dumps(filters_dict),
                "frequency": payload.frequency,
            },
        )
        row = await cur.fetchone()
        await db.commit()

    if not row:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to create alert.")

    alert_id, u_id, name, filters_json, freq, is_active, last_sent, last_count, created, updated = row
    filters_dict = filters_json if isinstance(filters_json, dict) else json.loads(filters_json or "{}")

    return LeadAlertResponse(
        id=alert_id,
        user_id=u_id,
        name=name,
        filters=LeadAlertFilters(**filters_dict),
        frequency=freq,
        is_active=is_active,
        last_sent_at=last_sent,
        last_lead_count=last_count or 0,
        created_at=created,
        updated_at=updated,
    )


async def update_user_alert(
    user_id: UUID,
    alert_id: UUID,
    payload: LeadAlertUpdate,
    tier: str,
    db: AsyncConnection,
) -> LeadAlertResponse:
    """Updates an existing lead alert."""
    async with db.cursor() as cur:
        await cur.execute(
            "SELECT id, is_active FROM user_lead_alerts WHERE id = %(id)s AND user_id = %(user_id)s;",
            {"id": alert_id, "user_id": user_id},
        )
        existing = await cur.fetchone()
        if not existing:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert nie został odnaleziony.")

        current_active = existing[1]

        # If activating a previously disabled alert, verify quota
        if payload.is_active is True and not current_active:
            limit = get_tier_alert_limit(tier)
            await cur.execute(
                "SELECT COUNT(*) FROM user_lead_alerts WHERE user_id = %(user_id)s AND is_active = TRUE;",
                {"user_id": user_id},
            )
            count_row = await cur.fetchone()
            active_count = count_row[0] if count_row else 0
            if active_count >= limit:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Osiągnięto limit aktywnych alertów w pakiecie ({active_count}/{limit}).",
                )

        updates = []
        params: dict[str, Any] = {"id": alert_id, "user_id": user_id}

        if payload.name is not None:
            updates.append(sql.SQL("name = %(name)s"))
            params["name"] = payload.name.strip()

        if payload.filters is not None:
            updates.append(sql.SQL("filters = %(filters)s::jsonb"))
            params["filters"] = json.dumps(payload.filters.model_dump(exclude_none=True))

        if payload.frequency is not None:
            updates.append(sql.SQL("frequency = %(frequency)s"))
            params["frequency"] = payload.frequency

        if payload.is_active is not None:
            updates.append(sql.SQL("is_active = %(is_active)s"))
            params["is_active"] = payload.is_active

        updates.append(sql.SQL("updated_at = CURRENT_TIMESTAMP"))

        query = sql.SQL(
            """
            UPDATE user_lead_alerts
            SET {updates}
            WHERE id = %(id)s AND user_id = %(user_id)s
            RETURNING id, user_id, name, filters, frequency, is_active,
                      last_sent_at, last_lead_count, created_at, updated_at;
            """
        ).format(updates=sql.SQL(", ").join(updates))

        await cur.execute(query, params)
        row = await cur.fetchone()
        await db.commit()

    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert nie został odnaleziony.")

    alert_id, u_id, name, filters_json, freq, is_active, last_sent, last_count, created, updated = row
    filters_dict = filters_json if isinstance(filters_json, dict) else json.loads(filters_json or "{}")

    return LeadAlertResponse(
        id=alert_id,
        user_id=u_id,
        name=name,
        filters=LeadAlertFilters(**filters_dict),
        frequency=freq,
        is_active=is_active,
        last_sent_at=last_sent,
        last_lead_count=last_count or 0,
        created_at=created,
        updated_at=updated,
    )


async def delete_user_alert(
    user_id: UUID,
    alert_id: UUID,
    db: AsyncConnection,
) -> bool:
    """Permanently deletes a lead alert."""
    async with db.cursor() as cur:
        await cur.execute(
            "DELETE FROM user_lead_alerts WHERE id = %(id)s AND user_id = %(user_id)s RETURNING id;",
            {"id": alert_id, "user_id": user_id},
        )
        row = await cur.fetchone()
        await db.commit()
    return bool(row)


async def trigger_test_alert_email(
    user_id: UUID,
    alert_id: UUID,
    db: AsyncConnection,
) -> dict[str, Any]:
    """Finds matching sample leads and dispatches a test email immediately."""
    async with db.cursor() as cur:
        await cur.execute(
            """
            SELECT a.name, a.filters, u.email, u.full_name, COALESCE(u.preferred_language, 'pl'), COALESCE(a.frequency, 'DAILY')
            FROM user_lead_alerts a
            JOIN users u ON u.id = a.user_id
            WHERE a.id = %(id)s AND a.user_id = %(user_id)s;
            """,
            {"id": alert_id, "user_id": user_id},
        )
        row = await cur.fetchone()

    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert nie został odnaleziony.")

    if len(row) >= 6:
        alert_name, filters_json, email, full_name, pref_lang, alert_freq = row[:6]
    else:
        alert_name, filters_json, email, full_name, pref_lang = row[:5]
        alert_freq = "DAILY"
    filters_dict = filters_json if isinstance(filters_json, dict) else json.loads(filters_json or "{}")

    # Search for matching companies
    filter_params = CompanyFilterParams(
        voivodeship=filters_dict.get("voivodeship"),
        city=filters_dict.get("city"),
        pkd=filters_dict.get("pkd"),
        legal_form=filters_dict.get("legal_form"),
        is_vat_active=filters_dict.get("is_vat_active"),
        has_email=filters_dict.get("has_email"),
        has_phone=filters_dict.get("has_phone"),
        has_website=filters_dict.get("has_website"),
        custom_domain_only=filters_dict.get("custom_domain_only"),
        limit=5,
    )
    items, pagination = await search_companies(db, filter_params, is_guest=False)
    matching_count = pagination.total_items if pagination else len(items)

    leads_sample = []
    for item in items:
        leads_sample.append(
            {
                "name": item.name,
                "tax_id": item.tax_id,
                "city": item.main_address.city if item.main_address else "Polska",
                "pkd_code": item.main_pkd.code if item.main_pkd else (item.pkd_codes[0] if item.pkd_codes else "N/A"),
                "pkd_desc": item.main_pkd.description if item.main_pkd else "",
                "has_email": bool(item.email or (item.contacts and any(c.type == "EMAIL" for c in item.contacts))),
                "has_phone": bool(
                    item.phone or (item.contacts and any(c.type in ("PHONE", "MOBILE") for c in item.contacts))
                ),
                "has_website": bool(
                    item.website or (item.contacts and any(c.type == "WEBSITE" for c in item.contacts))
                ),
                "has_custom_domain": bool(
                    item.contacts and any(c.type == "EMAIL" and c.is_custom_domain for c in item.contacts)
                ),
            }
        )

    res = await email_service.send_daily_lead_alert_email(
        email=email,
        user_name=full_name or "Użytkowniku",
        alert_name=alert_name,
        matching_count=max(matching_count, len(leads_sample)),
        leads=leads_sample,
        alert_id=str(alert_id),
        lang=pref_lang,
        frequency=alert_freq,
    )

    return {
        "status": "sent",
        "email": email,
        "matching_count": matching_count,
        "resend_response": res,
    }
